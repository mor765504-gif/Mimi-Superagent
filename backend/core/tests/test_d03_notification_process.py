"""D-D01 actual CoreServer startup: notification host registration gap.

This uses the configured privileged socket and real server constructor, with no
synthetic composition or authority injection and no network sender.
"""
import os
import json
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.server import CoreServer


class ActualStartupNotification(unittest.TestCase):
    def test_configured_unavailable_core_does_not_fall_back_to_offline(self):
        import asyncio
        from adapters.notify import WecomOutboxNotifier
        from assisthub_core.store import Store
        from assisthub_core.notification_delivery import NotificationFence
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        with tempfile.TemporaryDirectory(prefix='d03-live-missing-') as tmp:
            root = Path(tmp)
            store = Store(root/'db', root/'blobs')
            with NotificationFence(str(root/'db')+'.notification-fence').hold():
                pass
            store.close()
            mid = WecomOutboxNotifier(root/'spool').send_markdown('ordinary')
            adapter = FakeAdapter()
            with patch.dict(os.environ, {'ASSISTHUB_DB_PATH':str(root/'db'),
                    'ASSISTHUB_CORE_HOST_SOCKET':str(root/'unavailable.sock'),
                    'ASSISTHUB_WECOM_OWNER_USERID':'owner-id'}, clear=True):
                consumer = OutboxConsumer(root/'spool', lambda:adapter)
                asyncio.run(consumer.process_once())
            self.assertEqual(adapter.calls, [])
            self.assertTrue((root/'spool'/'new'/(mid+'.json')).exists())
            self.assertEqual(consumer.status()['blocked_reason'], 'notification_lookup_unavailable')

    def test_live_core_pins_open_store_before_gateway_construction(self):
        import asyncio
        from adapters.notify import WecomOutboxNotifier
        from assisthub_core.store import Store
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        with tempfile.TemporaryDirectory(prefix='d03-startup-swap-') as tmp:
            root = Path(tmp)
            writer = WecomOutboxNotifier(root/'spool')
            good = writer.send_markdown('unchanged')
            mid = writer.send_markdown('protected')
            server = CoreServer(root/'db', root/'blobs', root/'core.sock',
                                host_socket_path=root/'host.sock', service_scopes={})
            server.start()
            try:
                with server.store._lock:
                    server.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        ('nid','p','profile','k','{}','{}','channel','owner',mid,
                         'outbox-key','ui26','title','now','reserved'))
                    server.store.conn.commit()
                client = CoreClient(root/'host.sock')
                self.assertTrue(client.notification_lookup(mid))
                with self.assertRaises(CoreError):
                    CoreClient(root/'core.sock').notification_store_identity()
                env = dict(ASSISTHUB_DB_PATH=str(root/'db'), ASSISTHUB_CORE_HOST_SOCKET=str(root/'host.sock'),
                           ASSISTHUB_WECOM_OWNER_USERID='owner-id')
                adapter = FakeAdapter()
                with patch.dict(os.environ, env, clear=True):
                    asyncio.run(OutboxConsumer(root/'spool', lambda:adapter).process_once())
                self.assertEqual(adapter.calls, [('markdown','owner-id','unchanged')])
                self.assertTrue((root/'spool'/'sent'/(good+'.json')).exists())
                self.assertTrue((root/'spool'/'new'/(mid+'.json')).exists())
                other = Store(root/'other', root/'otherblobs'); other.close()
                original = client.notification_store_identity()
                for suffix in ('-wal','-shm'):
                    item = Path(str(root/'db')+suffix)
                    if item.exists(): item.rename(root/('retained'+suffix))
                os.replace(root/'other', root/'db')
                self.assertNotEqual((root/'db').stat().st_ino, original['db_ino'])
                self.assertEqual(client.notification_store_identity(), original)
                self.assertTrue(client.notification_lookup(mid))
                adapter = FakeAdapter()
                with patch.dict(os.environ, env, clear=True):
                    consumer = OutboxConsumer(root/'spool', lambda:adapter)
                    self.assertFalse(consumer.offline_store.lookup(mid))
                    asyncio.run(consumer.process_once())
                self.assertEqual(adapter.calls, [])
                self.assertTrue((root/'spool'/'new'/(mid+'.json')).exists())
            finally:
                server.stop()

    def test_offline_send_fences_actual_core_reservation(self):
        import threading
        from adapters.notify import WecomOutboxNotifier
        from adapters.notify.ui26_notifications import NotificationService, NotificationSources, ReservedOutbox, TrustedChannels
        from core.tests.test_ui26_notifications import AUTH, HermesFixture, FeedFixture, ConnectionsFixture
        with tempfile.TemporaryDirectory(prefix='d03-offline-race-') as tmp:
            root = Path(tmp)
            writer = WecomOutboxNotifier(root/'spool')
            mid = writer.send_markdown('ordinary')
            server = CoreServer(root/'db', root/'blobs', root/'core.sock', service_scopes={})
            server.start()
            service = NotificationService(server.store, ReservedOutbox(root/'spool'),
                NotificationSources(HermesFixture(), FeedFixture()),
                TrustedChannels(ConnectionsFixture(), {('alice','personal'):{'private':
                    dict(label='Private', to='chat:test-only', binding_target='personal/bot-native')}}))
            env = dict(os.environ, ASSISTHUB_DB_PATH=str(root/'db'),
                       ASSISTHUB_WECOM_OWNER_USERID='owner-id', PYTHONDONTWRITEBYTECODE='1')
            env.pop('ASSISTHUB_CORE_HOST_SOCKET', None)
            code = '''import asyncio,sys
from pathlib import Path
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
r=Path(sys.argv[1])
class A(FakeAdapter):
 async def _send_proactive_markdown(self,chat,content):
  (r/'effect').write_text('begun')
  while not (r/'release').exists(): await asyncio.sleep(.01)
  return await super()._send_proactive_markdown(chat,content)
asyncio.run(OutboxConsumer(r/'spool',lambda:A()).process_once())
'''
            proc = subprocess.Popen([sys.executable, '-B', '-c', code, str(root)], env=env)
            done, outcome = threading.Event(), []
            payload = dict(reference=dict(session_id='session-a', message_id='message-a'),
                           channel_id='private', action='notify', dedupe_key='race')
            def submit():
                try:
                    with patch('adapters.notify.ui26_notifications.uuid.uuid4',
                               side_effect=[uuid.UUID('11111111-1111-4111-8111-111111111111'), uuid.UUID(mid)]):
                        outcome.append(service.submit(AUTH, payload))
                except BaseException as exc:
                    outcome.append(exc)
                finally:
                    done.set()
            thread = None
            try:
                deadline = time.monotonic()+10
                while not (root/'effect').exists() and proc.poll() is None and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertTrue((root/'effect').exists())
                thread = threading.Thread(target=submit); thread.start()
                self.assertFalse(done.wait(.25), 'Core reservation crossed active send fence')
                (root/'release').write_text('go')
                self.assertEqual(proc.wait(timeout=10), 0)
                self.assertTrue(done.wait(10))
                self.assertEqual(outcome[0]['item']['outbox_id'], mid)
                self.assertTrue((root/'spool'/'sent'/(mid+'.receipt.json')).exists())
            finally:
                (root/'release').write_text('go')
                if proc.poll() is None:
                    proc.kill(); proc.wait(timeout=5)
                if thread is not None:
                    thread.join(10)
                server.stop()

    def test_offline_store_rejects_missing_swapped_files_and_unknown_schema(self):
        from assisthub_core.store import Store
        from assisthub_core.notification_delivery import NotificationFence
        from deploy.hermes.plugins.wecom_outbox.consumer import OfflineNotificationStore
        with tempfile.TemporaryDirectory(prefix='d03-offline-id-') as tmp:
            root = Path(tmp)
            db = root/'db'
            store = Store(db, root/'blobs')
            source_fence = NotificationFence(str(db)+'.notification-fence')
            with source_fence.hold():
                pass
            store.close()
            with self.assertRaises(OSError):
                OfflineNotificationStore(root/'missing')
            with self.assertRaises(PermissionError):
                OfflineNotificationStore('relative-db')
            cap = OfflineNotificationStore(db)
            fd = cap.acquire()
            try:
                self.assertFalse(cap.lookup('unknown'))
            finally:
                os.close(fd)
            fence = Path(str(db)+'.notification-fence')
            fence.rename(root/'old-fence')
            with self.assertRaises(OSError):
                cap.acquire()
            fence.write_text('')
            fence.chmod(0o600)
            with self.assertRaises(PermissionError):
                cap.acquire()
            with self.assertRaises(PermissionError):
                source_fence.acquire()
            fence.rename(root/'replacement-fence')
            (root/'old-fence').rename(fence)
            db.chmod(0o666)
            with self.assertRaises(PermissionError):
                cap.acquire()
            db.chmod(0o600)
            db.rename(root/'old-db')
            db.write_text('replacement')
            with self.assertRaises(PermissionError):
                cap.acquire()
            db.rename(root/'replacement-db')
            (root/'old-db').rename(db)
            import sqlite3
            conn = sqlite3.connect(db)
            conn.execute("UPDATE schema_meta SET value='999' WHERE key='schema_version'")
            conn.commit(); conn.close()
            fd = cap.acquire()
            try:
                with self.assertRaisesRegex(RuntimeError, 'notification_schema_unknown'):
                    cap.lookup('unknown')
            finally:
                os.close(fd)

    def test_offline_existing_core_store_allows_ordinary_but_blocks_reserved(self):
        import asyncio
        from adapters.notify import WecomOutboxNotifier
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        with tempfile.TemporaryDirectory(prefix='d03-offline-') as tmp:
            root = Path(tmp)
            writer = WecomOutboxNotifier(root/'spool')
            ordinary = writer.send_markdown('ordinary')
            reserved = writer.send_markdown('reserved')
            server = CoreServer(root/'db', root/'blobs', root/'core.sock', service_scopes={})
            server.start()
            with server.notification_fence.hold():
                server.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    ('nid', 'principal', 'profile', 'key', '{}', '{}', 'channel', 'owner',
                     reserved, 'reserved-key', 'ui26', 'title', 'now', 'published'))
                server.store.conn.commit()
            server.stop()
            adapter = FakeAdapter()
            with patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID':'owner-id'}, clear=True):
                consumer = OutboxConsumer(root/'spool', lambda:adapter, notification_db_path=root/'db')
                asyncio.run(consumer.process_once())
            self.assertEqual(adapter.calls, [('markdown', 'owner-id', 'ordinary')])
            self.assertTrue((root/'spool'/'sent'/(ordinary+'.json')).exists())
            self.assertTrue((root/'spool'/'new'/(reserved+'.json')).exists())

    def test_existing_reserved_id_with_ordinary_envelope_and_no_core_stays_queued(self):
        """Envelope bytes and writable fields cannot certify an ID as ordinary."""
        import asyncio
        from adapters.notify import WecomOutboxNotifier
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter

        with tempfile.TemporaryDirectory(prefix='d03-standalone-boundary-') as tmp:
            root = Path(tmp)
            writer = WecomOutboxNotifier(root/'spool', source='ordinary-producer')
            mid = writer.send_markdown('ordinary-looking payload')
            path = root/'spool'/'new'/(mid+'.json')
            original_bytes = path.read_bytes()
            server = CoreServer(root/'db', root/'blobs', root/'core.sock',
                                host_socket_path=root/'host.sock', service_scopes={})
            server.start()
            try:
                with server.store._lock:
                    server.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        ('nid', 'principal', 'profile', 'key', '{}', '{}', 'channel', 'owner',
                         mid, 'reserved-key', 'ui26', 'title', 'now', 'published'))
                    server.store.conn.commit()
                self.assertTrue(CoreClient(root/'host.sock').notification_lookup(mid))
            finally:
                server.stop()
            self.assertEqual(path.read_bytes(), original_bytes)
            adapter = FakeAdapter()
            with patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID':'owner-id'}, clear=True):
                consumer = OutboxConsumer(root/'spool', lambda:adapter)
                asyncio.run(consumer.process_once())
            self.assertEqual(adapter.calls, [])
            self.assertTrue(path.exists())
            self.assertEqual(consumer.status()['blocked_reason'], 'notification_lookup_unavailable')

    def test_separate_gateway_process_retains_protected_and_recovers_uncertain_journal(self):
        from adapters.notify.ui26_notifications import ReservedOutbox
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        with tempfile.TemporaryDirectory(prefix='d03-process-') as tmp:
            root = Path(tmp)
            mid = str(uuid.uuid4())
            setup = CoreServer(root/'db', root/'blobs', root/'setup.sock', service_scopes={})
            setup.start()
            try:
                with setup.store._lock:
                    setup.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        ('nid', 'principal', 'profile', 'key', '{}', '{}', 'channel', 'chat:test',
                         mid, 'outbox-key', 'ui26', 'title', 'now', 'published'))
                    setup.store.conn.commit()
            finally:
                setup.stop()
            writer = ReservedOutbox(root/'spool', source='ui26')
            writer.publish(mid, 'hello', to='chat:test', dedupe_key='outbox-key',
                           created_at=datetime.now(timezone.utc).isoformat())
            env = {'PATH': os.defpath, 'PYTHONDONTWRITEBYTECODE': '1',
                   'PYTHONPATH': os.pathsep.join((str(Path('core').resolve()), str(Path('.').resolve()))),
                   'ASSISTHUB_DB_PATH': str(root/'db'), 'ASSISTHUB_BLOB_DIR': str(root/'blobs'),
                   'ASSISTHUB_CORE_SOCKET': str(root/'core.sock'),
                   'ASSISTHUB_CORE_HOST_SOCKET': str(root/'host.sock')}
            core = subprocess.Popen([sys.executable, '-m', 'assisthub_core.server'], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            gateway = '''import asyncio,json,sys
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
a=FakeAdapter(); c=OutboxConsumer(sys.argv[1], lambda:a)
asyncio.run(c.process_once())
print(json.dumps({'calls':len(a.calls), 'reason':c.status()['blocked_reason']}))
'''
            try:
                deadline = time.monotonic() + 10
                while not (root/'host.sock').exists() and core.poll() is None and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertTrue((root/'host.sock').exists(), 'Core startup failed')
                first = subprocess.run([sys.executable, '-c', gateway, str(root/'spool')],
                                       env=env, text=True, capture_output=True, timeout=10, check=True)
                self.assertEqual(json.loads(first.stdout), {'calls': 0, 'reason': 'notification_fence_unavailable'})
                path = root/'spool'/'new'/(mid+'.json')
                self.assertTrue(path.exists())
                # Simulate a previously committed pre-send journal left by a crash.
                # This does not claim an actual in-flight process was killed.
                consumer = OutboxConsumer(root/'spool')
                message = json.loads(path.read_text())
                consumer._begin_send(consumer._receipt(path, message, 'sent', attempts=1, chat='test'))
                second = subprocess.run([sys.executable, '-c', gateway, str(root/'spool')],
                                        env=env, text=True, capture_output=True, timeout=10, check=True)
                self.assertEqual(json.loads(second.stdout)['calls'], 0)
                receipt = json.loads((root/'spool'/'failed'/(mid+'.receipt.json')).read_text())
                self.assertEqual(receipt['status'], 'delivery_unknown')
            finally:
                core.terminate()
                core.wait(timeout=10)
            self.assertEqual(core.returncode, 0)

    def test_module_entry_and_gateway_constructor_classify_across_processes(self):
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        with tempfile.TemporaryDirectory(prefix='d03-module-') as tmp:
            root = Path(tmp)
            env = {'PATH': os.defpath, 'PYTHONDONTWRITEBYTECODE': '1',
                   'PYTHONPATH': os.pathsep.join((str(Path('core').resolve()), str(Path('.').resolve()))),
                   'ASSISTHUB_DB_PATH': str(root/'db'), 'ASSISTHUB_BLOB_DIR': str(root/'blobs'),
                   'ASSISTHUB_CORE_SOCKET': str(root/'core.sock'),
                   'ASSISTHUB_CORE_HOST_SOCKET': str(root/'host.sock')}
            process = subprocess.Popen([sys.executable, '-m', 'assisthub_core.server'], env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 10
                while not (root/'host.sock').exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertTrue((root/'host.sock').exists(), 'Core startup failed')
                self.assertEqual((root/'host.sock').stat().st_mode & 0o077, 0)
                with patch.dict(os.environ, {'ASSISTHUB_CORE_HOST_SOCKET': str(root/'host.sock')}, clear=True):
                    consumer = OutboxConsumer(spool_dir=root/'spool')
                    self.assertFalse(consumer.notification_authority.lookup('not-reserved'))
            finally:
                process.terminate()
                process.wait(timeout=10)
            self.assertEqual(process.returncode, 0)

    def test_privileged_notification_lookup_is_wired_at_startup(self):
        with tempfile.TemporaryDirectory(prefix='d03-startup-') as tmp, patch.dict(os.environ, {}, clear=True):
            root = Path(tmp)
            server = CoreServer(root/'db', root/'blobs', root/'core.sock',
                                host_socket_path=root/'host.sock', service_scopes={})
            server.start()
            try:
                # An unknown reservation must classify as ordinary only when
                # the actual trusted notification host is registered and live.
                self.assertFalse(CoreClient(root/'host.sock').notification_lookup('not-reserved'))
                with server.store._lock:
                    server.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        ('nid', 'principal', 'profile', 'key', '{}', '{}', 'channel', 'target',
                         'reserved-id', 'outbox-key', 'ui26', 'title', 'now', 'reserved'))
                    server.store.conn.commit()
                self.assertTrue(CoreClient(root/'host.sock').notification_lookup('reserved-id'))
                with self.assertRaises(CoreError):
                    CoreClient(root/'core.sock').notification_lookup('reserved-id')
                # A broken authority query cannot be classified as ordinary.
                with patch.object(server.store, 'conn') as conn:
                    conn.execute.side_effect = RuntimeError('lookup failed')
                    with self.assertRaises(CoreError):
                        CoreClient(root/'host.sock').notification_lookup('reserved-id')
            finally:
                server.stop()
