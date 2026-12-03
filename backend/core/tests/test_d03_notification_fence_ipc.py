"""Actual owner socket must expose a fail-closed delivery authority."""
import tempfile
import fcntl
import json
import os
import subprocess
import sys
import threading
import time
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.server import CoreServer
from deploy.hermes.plugins.wecom_outbox.consumer import CoreNotificationLookup


class DeliveryWire(unittest.TestCase):
    def test_disconnect_waits_for_delivery_descriptor(self):
        from contextlib import contextmanager
        from adapters.ui26_connections import ConnectionService
        @contextmanager
        def port(row, message):
            req = {'version':'c-a/1.0', 'customer':{'id':'fixture'}, 'principal':{'id':'alice'},
                   'object':{'kind':'notification', 'id':row['outbox_id']}, 'action':'notification.send'}
            yield req, {'version':'c-a/1.0', 'request':req, 'outcome':'allow', 'reason':None}
        class Source:
            active = True
            def observe(self):
                return {'configured':True, 'authorized':True, 'healthy':True, 'target':'bot',
                        'permissions':['receive'], 'lifecycle_enabled':self.active}
            def activate(self, enabled): self.active = enabled
        with tempfile.TemporaryDirectory(prefix='d03-fence-') as tmp:
            root = Path(tmp)
            server = CoreServer(root/'db', root/'blobs', root/'core.sock', host_socket_path=root/'host.sock',
                                service_scopes={}, notification_delivery_port=port)
            server.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                ('nid', 'alice', 'profile', 'key', '{}', '{}', 'channel', 'chat:test', 'mid',
                 'outbox-key', 'ui26', 'title', 'now', 'published'))
            server.store.conn.execute('INSERT INTO ui26_source_bindings VALUES (?,?,?,?,?,?)',
                ('alice', 'profile', 'wecom', 'bot', 1, 1))
            server.store.conn.commit()
            server.start()
            sock = fd = None
            try:
                msg = {'id':'mid', 'to':'chat:test', 'dedupe_key':'outbox-key', 'source':'ui26', 'kind':'markdown',
                       'body': {'content': 'delivery fence fixture'}}
                sock, fd, _ = CoreClient(root/'host.sock').notification_acquire('mid', msg)
                source = Source()
                service = ConnectionService(server.store, {('alice','profile'):{'wecom':source}},
                    {('alice','profile'):{'wecom':{'read','disconnect'}}})
                entered, done, results = threading.Event(), threading.Event(), []
                def disconnect():
                    entered.set()
                    try:
                        results.append(service.action({'authenticated':True, 'principal':'alice', 'profile':'profile'},
                            {'source':'wecom','operation':'disconnect','request_key':'one','expected_version':1}))
                    finally: done.set()
                thread = threading.Thread(target=disconnect)
                thread.start(); self.assertTrue(entered.wait(2))
                self.assertFalse(done.wait(.2))
                self.assertTrue(source.active)
                os.close(fd); fd = None; sock.close(); sock = None
                self.assertTrue(done.wait(3)); thread.join()
                self.assertEqual(results[0]['status'], 'PASS')
                self.assertFalse(source.active)
            finally:
                if fd is not None: os.close(fd)
                if sock is not None: sock.close()
                server.stop()

    def test_process_send_and_interrupted_effect_never_reposts(self):
        from adapters.notify.ui26_notifications import ReservedOutbox
        with tempfile.TemporaryDirectory(prefix='d03-ipc-') as tmp:
            root = Path(tmp)
            mids = [str(uuid.uuid4()), str(uuid.uuid4())]
            setup = CoreServer(root/'db', root/'blobs', root/'setup.sock', service_scopes={})
            setup.start()
            try:
                for index, mid in enumerate(mids):
                    setup.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        ('nid'+str(index), 'alice', 'profile', 'key'+str(index), '{}', '{}', 'channel',
                         'chat:test', mid, 'outbox'+str(index), 'ui26', 'title', 'now', 'published'))
                    writer = ReservedOutbox(root/('spool'+str(index)), source='ui26')
                    writer.publish(mid, 'hello', to='chat:test', dedupe_key='outbox'+str(index),
                                   created_at=datetime.now(timezone.utc).isoformat())
                setup.store.conn.commit()
            finally:
                setup.stop()
            env = {'PATH': os.defpath, 'PYTHONDONTWRITEBYTECODE': '1',
                   'PYTHONPATH': os.pathsep.join((str(Path('core').resolve()), str(Path('.').resolve()))),
                   'ASSISTHUB_CORE_HOST_SOCKET': str(root/'host.sock')}
            host_code = '''import sys,signal
from contextlib import contextmanager
from pathlib import Path
from assisthub_core.server import CoreServer
r=Path(sys.argv[1])
@contextmanager
def trusted_test_port(row,message):
    if row['principal'] != 'alice' or message['body'] != {'content':'hello'}: raise PermissionError('denied')
    req={'version':'c-a/1.0','customer':{'id':'test-customer'},'principal':{'id':row['principal']},'object':{'kind':'notification','id':row['outbox_id']},'action':'notification.send'}
    yield req,{'version':'c-a/1.0','request':req,'outcome':'allow','reason':None}
s=CoreServer(r/'db',r/'blobs',r/'core.sock',host_socket_path=r/'host.sock',service_scopes={},notification_delivery_port=trusted_test_port)
s.start()
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(SystemExit(0)))
try:
    while True: signal.pause()
finally: s.stop()
'''
            gateway_code = '''import asyncio,json,sys
from pathlib import Path
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
class Adapter(FakeAdapter):
 async def _send_proactive_markdown(self,chat,content):
  Path(sys.argv[2]).write_text('effect-started')
  if sys.argv[3]=='hang': await asyncio.Event().wait()
  return await super()._send_proactive_markdown(chat,content)
a=Adapter(); c=OutboxConsumer(sys.argv[1],lambda:a)
asyncio.run(c.process_once())
print(json.dumps({'calls':len(a.calls)}))
'''
            core = subprocess.Popen([sys.executable, '-c', host_code, str(root)], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic()+10
                while not (root/'host.sock').exists() and core.poll() is None and time.monotonic()<deadline:
                    time.sleep(.05)
                self.assertTrue((root/'host.sock').exists())
                message = json.loads((root/'spool0'/'new'/(mids[0]+'.json')).read_text())
                message['body']['content'] = 'tampered'
                with self.assertRaises(CoreError) as rejected:
                    CoreClient(root/'host.sock').notification_acquire(mids[0], message)
                self.assertEqual(rejected.exception.code, 'SERVICE_REJECTED')
                with self.assertRaises(CoreError) as public:
                    CoreClient(root/'core.sock').notification_acquire(mids[0], message)
                self.assertEqual(public.exception.code, 'SERVICE_REJECTED')
                one = subprocess.run([sys.executable, '-c', gateway_code, str(root/'spool0'), str(root/'ack'), 'ack'],
                                     env=env, text=True, capture_output=True, timeout=10, check=True)
                self.assertEqual(json.loads(one.stdout)['calls'], 1)
                receipt = json.loads((root/'spool0'/'sent'/(mids[0]+'.receipt.json')).read_text())
                self.assertEqual(receipt['status'], 'sent')
                second = subprocess.Popen([sys.executable, '-c', gateway_code, str(root/'spool1'), str(root/'started'), 'hang'],
                                          env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    deadline = time.monotonic()+10
                    while not (root/'started').exists() and second.poll() is None and time.monotonic()<deadline:
                        time.sleep(.05)
                    self.assertTrue((root/'started').exists(), 'effect did not start')
                    # Core dies while gateway retains the transferred lock FD.
                    core.kill(); core.wait(timeout=10)
                    probe = os.open(str(root/'db')+'.notification-fence', os.O_RDWR)
                    try:
                        with self.assertRaises(BlockingIOError):
                            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    finally:
                        os.close(probe)
                finally:
                    second.kill(); second.wait(timeout=10)
                probe = os.open(str(root/'db')+'.notification-fence', os.O_RDWR)
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(probe)
                core = subprocess.Popen([sys.executable, '-c', host_code, str(root)], env=env,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                deadline = time.monotonic()+10
                while time.monotonic()<deadline:
                    try:
                        CoreClient(root/'host.sock', timeout=.2).call('ping')
                        break
                    except Exception:
                        time.sleep(.05)
                else:
                    self.fail('Core restart failed')
                retry = subprocess.run([sys.executable, '-c', gateway_code, str(root/'spool1'), str(root/'reposted'), 'ack'],
                                       env=env, text=True, capture_output=True, timeout=10, check=True)
                self.assertEqual(json.loads(retry.stdout)['calls'], 0)
                self.assertFalse((root/'reposted').exists())
                receipt = json.loads((root/'spool1'/'failed'/(mids[1]+'.receipt.json')).read_text())
                self.assertEqual(receipt['status'], 'delivery_unknown')
            finally:
                core.terminate(); core.wait(timeout=10)

    def test_gateway_lookup_exposes_effect_authority(self):
        self.assertTrue(callable(getattr(CoreNotificationLookup('/nonexistent'),
                                         'send_if_current', None)))

    def test_unconfigured_delivery_is_registered_but_unavailable(self):
        with tempfile.TemporaryDirectory(prefix='d03-wire-') as tmp:
            root = Path(tmp)
            server = CoreServer(root/'db', root/'blobs', root/'core.sock',
                                host_socket_path=root/'host.sock', service_scopes={})
            server.start()
            try:
                with self.assertRaises(CoreError) as caught:
                    CoreClient(root/'host.sock').call('ui26_notification_delivery',
                        {'operation': 'status', 'args': {}})
                self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')
            finally:
                server.stop()
