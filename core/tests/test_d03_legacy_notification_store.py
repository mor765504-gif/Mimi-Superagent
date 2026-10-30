"""Offline classification and cooperative Store reservation fencing."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from adapters.notify import WecomOutboxNotifier
from adapters.notify.ui26_notifications import NotificationService, NotificationSources, ReservedOutbox, TrustedChannels
from assisthub_core.notification_delivery import NotificationFence
from assisthub_core.store import Store
from core.tests.test_ui26_notifications import AUTH, HermesFixture, FeedFixture, ConnectionsFixture


def legacy_store(root):
    from assisthub_core import contracts, store as module
    with patch.object(contracts,'SCHEMA_VERSION',18), patch.object(module,'MIGRATIONS',
            [(version,path) for version,path in module.MIGRATIONS if version <= 18]):
        return Store(root/'db',root/'blobs')


MIGRATION_AND_RESERVATION = '''import json,sys,uuid
from pathlib import Path
from unittest.mock import patch
from assisthub_core.store import Store
from adapters.notify.ui26_notifications import NotificationService,NotificationSources,ReservedOutbox,TrustedChannels
from core.tests.test_ui26_notifications import AUTH,HermesFixture,FeedFixture,ConnectionsFixture
r=Path(sys.argv[1]);mid=sys.argv[2]
(r/'migration-started').write_text('started')
s=Store(r/'db',r/'blobs')
try:
 count=s.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0]
 (r/'migration-complete').write_text(json.dumps({'version':s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'rows_before_reservation':count}))
 service=NotificationService(s,ReservedOutbox(r/'spool'),NotificationSources(HermesFixture(),FeedFixture()),
  TrustedChannels(ConnectionsFixture(),{('alice','personal'):{'private':dict(label='Private',to='chat:test-only',binding_target='personal/bot-native')}}))
 payload=dict(reference=dict(session_id='session-a',message_id='message-a'),channel_id='private',action='notify',dedupe_key='race')
 with patch('adapters.notify.ui26_notifications.uuid.uuid4',side_effect=[uuid.UUID('11111111-1111-4111-8111-111111111111'),uuid.UUID(mid)]):
  result=service.submit(AUTH,payload)
 (r/'reservation').write_text(result['item']['outbox_id'])
finally:s.close()
'''


def wait_for(path, process, timeout=8):
    deadline=time.monotonic()+timeout
    while not path.exists() and process.poll() is None and time.monotonic()<deadline:
        time.sleep(.02)
    return path.exists()


class ClassificationTests(unittest.TestCase):
    def test_store_failure_releases_writer_lock_and_close_is_idempotent(self):
        with tempfile.TemporaryDirectory(prefix='d03-fence-init-') as tmp:
            root=Path(tmp).resolve(); fence=root/'db.notification-fence'
            fence.write_text('');fence.chmod(0o666)
            with self.assertRaises(PermissionError): Store(root/'db',root/'blobs')
            self.assertFalse((root/'db').exists())
            fence.chmod(0o600)
            store=Store(root/'db',root/'blobs')
            self.assertEqual(store.notification_fence.path,str(root/'db.notification-fence'))
            store.close();store.close()
            successor=Store(root/'db',root/'blobs');successor.close()

    def test_maintained_incremental_v17_to_v18_classifies_without_migration(self):
        import asyncio
        from assisthub_core import contracts, store as module
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        with tempfile.TemporaryDirectory(prefix='d03-v18-incremental-') as tmp:
            root=Path(tmp).resolve()
            with patch.object(contracts,'SCHEMA_VERSION',17),patch.object(module,'MIGRATIONS',
                    [(v,p) for v,p in module.MIGRATIONS if v <= 17]):
                first=Store(root/'db',root/'blobs');first.close()
            with patch.object(contracts,'SCHEMA_VERSION',18),patch.object(module,'MIGRATIONS',
                    [(v,p) for v,p in module.MIGRATIONS if v <= 18]):
                store=Store(root/'db',root/'blobs')
            self.addCleanup(store.close)
            self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'18')
            mid=WecomOutboxNotifier(root/'spool').send_markdown('fixture')
            adapter=FakeAdapter()
            with patch.dict(os.environ,{'ASSISTHUB_WECOM_OWNER_USERID':'owner'},clear=True):
                asyncio.run(OutboxConsumer(root/'spool',lambda:adapter,notification_db_path=store.db_path).process_once())
            self.assertEqual(len(adapter.calls),1)
            self.assertTrue((root/'spool/sent'/(mid+'.json')).exists())
            self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'18')
            store.close()

    def test_altered_extra_and_disguised_schema_stays_queued(self):
        import asyncio
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        mutations=(
            ('ALTER TABLE tasks ADD COLUMN unexpected TEXT',),
            ('CREATE TABLE ui26_notifications (outbox_id TEXT)',),
            ('CREATE TRIGGER disguised_reservation AFTER INSERT ON tasks BEGIN SELECT 1; END',),
            ('CREATE INDEX injected_tasks ON tasks(title)',),
            ('DROP VIEW source_event_latest',),
            ('DROP VIEW source_event_latest','CREATE VIEW source_event_latest AS SELECT * FROM source_events'),
        )
        for statements in mutations:
            with self.subTest(statements=statements), tempfile.TemporaryDirectory(prefix='d03-v18-forge-') as tmp:
                root=Path(tmp).resolve(); store=legacy_store(root)
                with store.notification_fence.hold():
                    for statement in statements: store.conn.execute(statement)
                mid=WecomOutboxNotifier(root/'spool').send_markdown('fixture')
                adapter=FakeAdapter()
                with patch.dict(os.environ,{'ASSISTHUB_WECOM_OWNER_USERID':'owner'},clear=True):
                    consumer=OutboxConsumer(root/'spool',lambda:adapter,notification_db_path=store.db_path)
                    asyncio.run(consumer.process_once())
                self.assertEqual(adapter.calls,[])
                self.assertTrue((root/'spool/new'/(mid+'.json')).exists())
                self.assertEqual(consumer.status()['blocked_reason'],'notification_lookup_unavailable')
                store.close()

    def test_unknown_schema_versions_never_classify_ordinary(self):
        import asyncio
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        with tempfile.TemporaryDirectory(prefix='d03-v18-version-') as tmp:
            root=Path(tmp).resolve();store=legacy_store(root);self.addCleanup(store.close)
            mid=WecomOutboxNotifier(root/'spool').send_markdown('fixture')
            for version in (*range(19,38),39):
                with self.subTest(version=version):
                    with store.notification_fence.hold():
                        store.conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'",(str(version),))
                    adapter=FakeAdapter()
                    with patch.dict(os.environ,{'ASSISTHUB_WECOM_OWNER_USERID':'owner'},clear=True):
                        consumer=OutboxConsumer(root/'spool',lambda:adapter,notification_db_path=store.db_path)
                        asyncio.run(consumer.process_once())
                    self.assertEqual(adapter.calls,[])
                    self.assertTrue((root/'spool/new'/(mid+'.json')).exists())


class BareStoreFenceTests(unittest.TestCase):
    def test_legacy_send_finishes_before_migration_and_actual_reservation(self):
        import sqlite3
        with tempfile.TemporaryDirectory(prefix='d03-v18-order-') as tmp:
            root=Path(tmp).resolve(); store=legacy_store(root);store.close()
            mid=WecomOutboxNotifier(root/'spool').send_markdown('ordinary')
            sender_code='''import asyncio,sys
from pathlib import Path
from types import SimpleNamespace
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
r=Path(sys.argv[1])
class A:
 is_connected=True;_ws=SimpleNamespace(closed=False)
 async def _send_proactive_markdown(self,chat,content):
  (r/'effect').write_text('started')
  while not (r/'release').exists():await asyncio.sleep(.01)
  return {'errcode':0,'headers':{'req_id':'fixture'}}
asyncio.run(OutboxConsumer(r/'spool',lambda:A(),notification_db_path=r/'db').process_once())
'''
            env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','ASSISTHUB_WECOM_OWNER_USERID':'owner'}
            env.pop('ASSISTHUB_CORE_HOST_SOCKET',None)
            sender=subprocess.Popen([sys.executable,'-B','-c',sender_code,str(root)],env=env)
            migration=None
            try:
                self.assertTrue(wait_for(root/'effect',sender),'legacy consumer did not start')
                migration=subprocess.Popen([sys.executable,'-B','-c',MIGRATION_AND_RESERVATION,str(root),mid],env=env)
                self.assertTrue(wait_for(root/'migration-started',migration))
                time.sleep(.3)
                self.assertIsNone(migration.poll())
                self.assertFalse((root/'migration-complete').exists())
                with sqlite3.connect((root/'db').as_uri()+'?mode=ro',uri=True) as check:
                    self.assertEqual(check.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'18')
                    self.assertIsNone(check.execute("SELECT 1 FROM sqlite_schema WHERE name='ui26_notifications'").fetchone())
                (root/'release').write_text('go')
                self.assertEqual(sender.wait(timeout=8),0)
                self.assertEqual(migration.wait(timeout=8),0)
                self.assertEqual(json.loads((root/'migration-complete').read_text()),{'version':'38','rows_before_reservation':0})
                self.assertEqual((root/'reservation').read_text(),mid)
            finally:
                (root/'release').write_text('go')
                for process in (sender,migration):
                    if process is not None and process.poll() is None:process.kill();process.wait(timeout=5)

    def test_migration_and_reservation_first_blocks_offline_effect(self):
        import asyncio
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        with tempfile.TemporaryDirectory(prefix='d03-v18-first-') as tmp:
            root=Path(tmp).resolve();store=legacy_store(root);store.close()
            mid=WecomOutboxNotifier(root/'spool').send_markdown('ordinary')
            env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'};env.pop('ASSISTHUB_CORE_HOST_SOCKET',None)
            process=subprocess.run([sys.executable,'-B','-c',MIGRATION_AND_RESERVATION,str(root),mid],env=env,capture_output=True,text=True,timeout=8)
            self.assertEqual(process.returncode,0,process.stderr)
            self.assertEqual(json.loads((root/'migration-complete').read_text()),{'version':'38','rows_before_reservation':0})
            self.assertEqual((root/'reservation').read_text(),mid)
            adapter=FakeAdapter()
            with patch.dict(os.environ,{'ASSISTHUB_WECOM_OWNER_USERID':'owner'},clear=True):
                consumer=OutboxConsumer(root/'spool',lambda:adapter,notification_db_path=root/'db')
                asyncio.run(consumer.process_once())
            self.assertEqual(adapter.calls,[])
            self.assertTrue((root/'spool/new'/(mid+'.json')).exists())

    def test_actual_direct_reservation_cannot_cross_ordinary_effect(self):
        with tempfile.TemporaryDirectory(prefix='d03-bare-race-') as tmp:
            root=Path(tmp).resolve(); store=Store(root/'db',root/'blobs')
            self.addCleanup(store.close)
            fence=getattr(store,'notification_fence',None) or NotificationFence(store.db_path+'.notification-fence')
            with fence.hold(): pass
            mid=WecomOutboxNotifier(root/'spool').send_markdown('ordinary')
            service=NotificationService(store,ReservedOutbox(root/'spool'),
                NotificationSources(HermesFixture(),FeedFixture()),
                TrustedChannels(ConnectionsFixture(),{('alice','personal'):{'private':
                    dict(label='Private',to='chat:test-only',binding_target='personal/bot-native')}}))
            code='''import asyncio,sys
from pathlib import Path
from types import SimpleNamespace
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
r=Path(sys.argv[1])
class A:
 is_connected=True;_ws=SimpleNamespace(closed=False)
 async def _send_proactive_markdown(self,chat,content):
  (r/'effect').write_text('started')
  while not (r/'release').exists(): await asyncio.sleep(.01)
  return {'errcode':0,'headers':{'req_id':'fixture'}}
asyncio.run(OutboxConsumer(r/'spool',lambda:A(),notification_db_path=r/'db').process_once())
'''
            env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','ASSISTHUB_WECOM_OWNER_USERID':'owner'}
            env.pop('ASSISTHUB_CORE_HOST_SOCKET',None)
            child=subprocess.Popen([sys.executable,'-B','-c',code,str(root)],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            done=threading.Event(); result=[]; writer=None
            try:
                until=time.monotonic()+8
                while not (root/'effect').exists() and child.poll() is None and time.monotonic()<until: time.sleep(.02)
                self.assertTrue((root/'effect').exists(),'actual consumer did not enter effect')
                payload=dict(reference=dict(session_id='session-a',message_id='message-a'),channel_id='private',action='notify',dedupe_key='race')
                def reserve():
                    try:
                        with patch('adapters.notify.ui26_notifications.uuid.uuid4',side_effect=[uuid.UUID('11111111-1111-4111-8111-111111111111'),uuid.UUID(mid)]):
                            result.append(service.submit(AUTH,payload))
                    except BaseException as error:result.append(error)
                    finally:done.set()
                writer=threading.Thread(target=reserve);writer.start()
                crossed=done.wait(.5)
                if crossed:
                    with store._lock: row=store.conn.execute('SELECT outbox_id FROM ui26_notifications WHERE outbox_id=?',(mid,)).fetchone()
                    print('RESERVATION_DURING_EFFECT',bool(row),flush=True)
                self.assertFalse(crossed,'direct same-ID reservation crossed ordinary effect fence')
                (root/'release').write_text('go')
                self.assertEqual(child.wait(timeout=8),0)
                self.assertTrue(done.wait(8));writer.join(8)
                self.assertEqual(result[0]['item']['outbox_id'],mid)
            finally:
                (root/'release').write_text('go')
                if child.poll() is None:child.kill();child.wait(timeout=5)
                if writer is not None:writer.join(5)
                child.stdout.close(); child.stderr.close()
