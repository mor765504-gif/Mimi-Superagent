"""Actual Core Store + native outbox/consumer. Synthetic remote ACKs only."""
import asyncio
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from assisthub_core.store import Store
from adapters.notify.outbox import atomic_json
from adapters.notify.ui26_notifications import (
    NotificationService, NotificationSources, TrustedChannels, ReservedOutbox,
    NotificationError, NotificationHost, NotificationDeliveryAuthority)
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer

AUTH = dict(authenticated=True, principal='alice', profile='personal', allowed_sessions=['session-a'], allowed_seats=[])

class HermesFixture:
    def __init__(self):
        self.calls = []
    def __call__(self, path):
        self.calls.append(path)
        return dict(session_id='session-a', data=[dict(id='message-a', session_id='session-a', content='Real reader synthetic content')])

class FeedFixture:
    def detail(self, identity, content_id):
        if content_id == 'bilibili:BV-native':
            return dict(content_id=content_id, title='Source title', summary='Summary', url='https://example.invalid/native')

class ConnectionsFixture:
    def __init__(self):
        self.allowed = True
    def read_binding(self, identity, source, **kwargs):
        if not self.allowed:
            raise NotificationError('binding_revoked', 403)
        return object(), dict(binding_target='personal/bot-native')

class AdapterFixture:
    is_connected = True
    _ws = SimpleNamespace(closed=False)
    def __init__(self):
        self.calls = []
    async def _send_proactive_markdown(self, chat, content):
        self.calls.append((chat, content))
        return dict(errcode=0, headers={'req_id': 'fixture-remote-ack'})

class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root/'core.sqlite3', self.root/'blobs')
        self.addCleanup(lambda: self.store.close())
        # Older feature branches predate I0's registered migration. Current
        # Store already installs it; never execute non-idempotent DDL twice.
        if self.store.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui26_notifications'").fetchone() is None:
            self.store.conn.executescript((Path(__file__).parents[1]/'assisthub_core/ui26_schema_notifications.sql').read_text())
        self.auth = deepcopy(AUTH)
        self.hermes, self.connections = HermesFixture(), ConnectionsFixture()
        self.channels = TrustedChannels(self.connections, {
            ('alice', 'personal'): {'private': dict(label='Private', to='chat:test-only', binding_target='personal/bot-native')},
            ('bob', 'personal'): {'private': dict(label='Private', to='chat:bob-only', binding_target='personal/bot-native')}})
        self.notifier = ReservedOutbox(self.root/'spool', source='ui26_notifications')
        self.make_service()
        self.payload = dict(reference=dict(session_id='session-a', message_id='message-a'), channel_id='private', action='notify', dedupe_key='explicit-action-one')

    def make_service(self):
        self.service = NotificationService(self.store, self.notifier, NotificationSources(self.hermes, FeedFixture()), self.channels)

    def submit(self):
        return self.service.submit(self.auth, self.payload)['item']

    def row(self, item):
        with self.store._lock:
            return self.service._row('alice', 'personal', nid=item['notification_id'])

    def receipt(self, item, status, **fields):
        row = self.row(item)
        value = dict(v=1, id=item['outbox_id'], status=status, to=row['target'], dedupe_key=row['outbox_key'], source=row['source'], at=123456, **fields)
        folder = 'sent' if status in ('sent', 'deduplicated') else 'failed'
        atomic_json(self.notifier.spool_dir, self.notifier.spool_dir/folder/(item['outbox_id']+'.receipt.json'), value)
        return value

    def current(self):
        return self.service.list(self.auth)['items'][0]

    def authority(self):
        async def fence(mid, callback):
            request = {'version':'c-a/1.0', 'customer':{'id':'fixture'},
                       'principal':{'id':'alice'}, 'object':{'kind':'notification', 'id':mid},
                       'action':'notification.send'}
            response = {'version':'c-a/1.0', 'request':request, 'outcome':'allow', 'reason':None}
            return await callback(self.auth, request, response)
        return NotificationDeliveryAuthority(self.service, fence)

    def test_queued_then_strict_consumer_ack_is_delivered_without_resend(self):
        item = self.submit()
        self.assertEqual(item['status'], 'queued')
        self.assertFalse(item['delivered'])
        adapter = AdapterFixture()
        asyncio.run(OutboxConsumer(self.notifier.spool_dir, lambda:adapter, notification_authority=self.authority()).process_once())
        self.assertEqual(len(adapter.calls), 1)
        self.assertEqual(self.current()['status'], 'sent')
        self.assertTrue(self.current()['delivered'])
        self.assertEqual(self.current()['remote_receipt_id'], 'fixture-remote-ack')
        replay = self.submit()
        self.assertEqual(replay['outbox_id'], item['outbox_id'])
        asyncio.run(OutboxConsumer(self.notifier.spool_dir, lambda:adapter, notification_authority=self.authority()).process_once())
        self.assertEqual(len(adapter.calls), 1)

    def test_missing_remote_ack_stays_unknown_without_resend(self):
        item = self.submit()
        adapter = AdapterFixture()
        async def missing_ack(chat, content):
            adapter.calls.append((chat, content))
            return dict(errcode=0)
        adapter._send_proactive_markdown = missing_ack
        asyncio.run(OutboxConsumer(self.notifier.spool_dir, lambda:adapter, notification_authority=self.authority()).process_once())
        self.assertEqual(self.current()['status'], 'delivery_unknown')
        self.assertFalse(self.current()['delivered'])
        self.assertEqual(self.submit()['outbox_id'], item['outbox_id'])
        asyncio.run(OutboxConsumer(self.notifier.spool_dir, lambda:adapter, notification_authority=self.authority()).process_once())
        self.assertEqual(len(adapter.calls), 1)

    def test_core_id_classification_survives_mutable_marker_and_revocation(self):
        item = self.submit()
        path = self.notifier.spool_dir/'new'/(item['outbox_id']+'.json')
        message = json.loads(path.read_text())
        message['dedupe_key'] = 'changed'
        atomic_json(self.notifier.spool_dir, path, message)
        adapter = AdapterFixture()
        authority = self.authority()
        self.assertTrue(authority.lookup(item['outbox_id']))
        asyncio.run(OutboxConsumer(self.notifier.spool_dir, lambda:adapter, notification_authority=authority).process_once())
        self.assertEqual(adapter.calls, [])
        self.assertEqual(json.loads((self.notifier.spool_dir/'failed'/(item['outbox_id']+'.receipt.json')).read_text())['status'], 'rejected')
        self.payload['dedupe_key'] = 'revoked'
        revoked = self.submit()
        self.connections.allowed = False
        asyncio.run(OutboxConsumer(self.notifier.spool_dir, lambda:adapter, notification_authority=authority).process_once())
        self.assertEqual(adapter.calls, [])
        self.assertEqual(self.service.query(self.auth, revoked['notification_id'])['item']['status'], 'rejected')

    def test_lookup_unavailable_retains_queue_without_send(self):
        item = self.submit()
        adapter = AdapterFixture()
        authority = self.authority()
        with patch.object(authority, 'lookup', side_effect=OSError('unavailable')):
            consumer = OutboxConsumer(self.notifier.spool_dir, lambda:adapter, notification_authority=authority)
            with self.assertLogs('deploy.hermes.plugins.wecom_outbox.consumer', level='ERROR') as logs:
                asyncio.run(consumer.process_once())
                asyncio.run(consumer.process_once())
            self.assertEqual(len(logs.output), 1)
            self.assertIn('Core notification lookup unavailable', logs.output[0])
        self.assertEqual(adapter.calls, [])
        self.assertEqual(consumer.status()['blocked_reason'], 'notification_lookup_unavailable')
        self.assertEqual(self.service.query(self.auth, item['notification_id'])['item']['status'], 'queued')

    def test_revoke_and_effect_share_injected_fence(self):
        item = self.submit()
        adapter = AdapterFixture()
        async def scenario():
            lock = asyncio.Lock()
            waiting = asyncio.Event()
            async def fence(mid, callback):
                waiting.set()
                async with lock:
                    request = {'version':'c-a/1.0', 'customer':{'id':'fixture'},
                               'principal':{'id':'alice'}, 'object':{'kind':'notification', 'id':mid},
                               'action':'notification.send'}
                    return await callback(self.auth, request,
                        {'version':'c-a/1.0', 'request':request, 'outcome':'allow', 'reason':None})
            async with lock:
                task = asyncio.create_task(OutboxConsumer(self.notifier.spool_dir, lambda:adapter,
                    notification_authority=NotificationDeliveryAuthority(self.service, fence)).process_once())
                await asyncio.wait_for(waiting.wait(), 2)
                self.auth['allowed_sessions'] = []
            await task
        asyncio.run(scenario())
        self.assertEqual(adapter.calls, [])
        receipt = json.loads((self.notifier.spool_dir/'failed'/(item['outbox_id']+'.receipt.json')).read_text())
        self.assertEqual(receipt['status'], 'rejected')

    def test_all_terminal_statuses_preserve_native_meaning(self):
        for status in ('sent', 'deduplicated', 'failed', 'rejected', 'delivery_unknown'):
            with self.subTest(status=status):
                self.payload['dedupe_key'] = status
                item = self.submit()
                self.receipt(item, status)
                actual = next(x for x in self.service.list(self.auth)['items'] if x['notification_id'] == item['notification_id'])
                self.assertEqual(actual['status'], status)
                self.assertFalse(actual['delivered'])

    def test_valid_remote_ack_and_alias_require_same_target_and_key(self):
        item = self.submit()
        self.receipt(item, 'sent', remote_receipt_id='remote-ACK-1')
        self.assertTrue(self.current()['delivered'])
        alias = self.receipt(item, 'deduplicated', duplicate_of='11111111-1111-4111-8111-111111111111')
        original = dict(alias, id=alias['duplicate_of'], status='sent', remote_receipt_id='original-ACK')
        original.pop('duplicate_of')
        path = self.notifier.spool_dir/'sent'/(original['id']+'.receipt.json')
        atomic_json(self.notifier.spool_dir, path, original)
        self.assertEqual(self.current()['remote_receipt_id'], 'original-ACK')
        for field in ('to', 'dedupe_key'):
            changed = dict(original, **{field:'wrong'})
            atomic_json(self.notifier.spool_dir, path, changed)
            self.assertFalse(self.current()['delivered'])
        atomic_json(self.notifier.spool_dir, path, dict(original, status='deduplicated', duplicate_of=item['outbox_id']))
        self.assertFalse(self.current()['delivered'])
        path.unlink()
        self.assertFalse(self.current()['delivered'])

    def test_supplied_pr369_successful_receipt_helper_is_consumed_when_present(self):
        from adapters.notify import receipts
        # Backend-owned, pinned upstream code fixture; no lab evidence cache needed.
        fixture = Path(__file__).resolve().parents[2]/'tests/ui26/notifications/fixtures/pr369-receipts.patch'
        patch_bytes = fixture.read_bytes()
        self.assertEqual(hashlib.sha256(patch_bytes).hexdigest(),
                         '4795f07c55fbec581a0c620a84afcb15db42bfd01a6ad814fab731e08b0aee59')
        patch_text = patch_bytes.decode('utf-8')
        hunk = patch_text.split('diff --git a/adapters/notify/receipts.py',1)[1].split('diff --git ',1)[0]
        added = '\n'.join(line[1:] for line in hunk.splitlines() if line.startswith('+') and not line.startswith('+++'))
        namespace = dict(read_receipt=receipts.read_receipt)
        exec(compile(added, 'supplied-PR369-receipts-addition', 'exec'), namespace)
        with patch.object(receipts, 'successful_receipt', namespace['successful_receipt'], create=True):
            item = self.submit()
            self.receipt(item, 'sent', remote_receipt_id='PR369-fixture-ACK')
            self.assertTrue(self.current()['delivered'])
            self.receipt(item, 'sent')
            self.assertFalse(self.current()['delivered'])

    def test_invalid_ack_or_intent_cannot_be_delivered(self):
        item = self.submit()
        for ack in (None, '', '   ', False, 42):
            self.receipt(item, 'sent', remote_receipt_id=ack)
            self.assertFalse(self.current()['delivered'])
        self.receipt(item, 'sent', remote_receipt_id='ack')
        path = self.notifier.spool_dir/'sent'/(item['outbox_id']+'.receipt.json')
        row = json.loads(path.read_text()); row['to'] = 'chat:other'
        atomic_json(self.notifier.spool_dir, path, row)
        self.assertEqual(self.current()['status'], 'delivery_unknown')
        self.assertFalse(self.current()['delivered'])

    def test_read_survives_core_reopen_and_is_scoped_idempotent(self):
        item = self.submit()
        read = self.service.mark_read(self.auth, item['notification_id'])['item']
        self.assertEqual(self.service.mark_read(self.auth, item['notification_id'])['item']['read_at'], read['read_at'])
        self.store.close()
        self.store = Store(self.root/'core.sqlite3', self.root/'blobs')
        self.make_service()
        self.assertEqual(self.current()['read_at'], read['read_at'])
        bob = dict(self.auth, principal='bob')
        self.assertEqual(self.service.list(bob)['items'], [])
        with self.assertRaises(NotificationError):
            self.service.mark_read(bob, item['notification_id'])
        self.assertEqual(len(list((self.notifier.spool_dir/'new').glob('*.json'))), 1)
        self.assertEqual(self.current()['status'], 'queued')

    def test_replay_unknown_and_publish_crash_never_publish_again(self):
        original_publish = self.notifier.publish
        def ambiguous(*args, **kwargs):
            original_publish(*args, **kwargs)
            raise OSError('synthetic lost enqueue response')
        with patch.object(self.notifier, 'publish', side_effect=ambiguous) as publish:
            with self.assertRaises(NotificationError) as raised:
                self.submit()
            nid = raised.exception.details['item']['notification_id']
            replay = self.submit()
            self.assertEqual(replay['notification_id'], nid)
            self.assertEqual(publish.call_count, 1)
        self.receipt(replay, 'delivery_unknown')
        self.assertEqual(self.submit()['outbox_id'], replay['outbox_id'])
        self.assertEqual(self.current()['status'], 'delivery_unknown')
        self.assertEqual(len(list((self.notifier.spool_dir/'new').glob('*.json'))), 1)

    def test_reservation_before_publish_failure_and_missing_envelope_stay_unknown(self):
        with patch.object(self.notifier, 'publish', side_effect=OSError('before publish')) as publish:
            with self.assertRaises(NotificationError):
                self.submit()
            self.assertEqual(self.submit()['status'], 'delivery_unknown')
            self.assertEqual(publish.call_count, 1)
        self.assertEqual(list((self.notifier.spool_dir/'new').glob('*.json')), [])

    def test_dedupe_conflict_auth_revoke_and_body_injection(self):
        self.submit()
        self.assertTrue(self.service.submit(self.auth, self.payload)['replayed'])
        changed = dict(self.payload, reference={'content_id': 'bilibili:BV-native'})
        with self.assertRaises(NotificationError) as error:
            self.service.submit(self.auth, changed)
        self.assertEqual(error.exception.status, 409)
        for field in ('principal', 'to', 'content'):
            with self.assertRaises(NotificationError):
                self.service.submit(self.auth, dict(self.payload, **{field:'attacker'}))
        self.connections.allowed = False
        with self.assertRaises(NotificationError):
            self.submit()
        self.assertEqual(self.service.list(dict(self.auth, allowed_sessions=[]))['items'], [])
        for auth in ({}, dict(self.auth, authenticated=False), dict(self.auth, allowed_sessions=[])):
            with self.assertRaises(NotificationError):
                self.service.submit(auth, self.payload)

    def test_feed_reference_actual_reader_and_no_open_send(self):
        self.assertEqual(self.service.list(self.auth), {'items': []})
        self.assertEqual(len(self.service.channels(self.auth)['channels']), 1)
        self.assertEqual(list((self.notifier.spool_dir/'new').glob('*.json')), [])
        self.payload['reference'] = {'content_id':'bilibili:BV-native'}
        item = self.submit()
        self.assertEqual(item['reference'], self.payload['reference'])
        self.assertEqual(item['title'], 'Source title')
        self.assertEqual(self.hermes.calls, [])

    def test_host_selector_does_not_trust_payload_identity(self):
        host = NotificationHost(self.service, lambda selector: self.auth if selector == 'host-only' else {})
        valid = dict(selector='host-only', operation='submit', payload=self.payload)
        self.assertEqual(host.call(valid)['item']['status'], 'queued')
        bad = dict(valid, selector='other')
        self.assertEqual(host.call(bad)['notification_error']['status'], 401)
        self.assertEqual(host.call(dict(valid, principal='alice'))['notification_error']['code'], 'invalid_host_request')

if __name__ == '__main__':
    unittest.main()
