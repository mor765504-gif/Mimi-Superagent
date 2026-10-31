"""Real notification host reservation with a signed native source fixture."""
import tempfile
import asyncio
import os
import json
import multiprocessing
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from adapters.notify.ui26_notifications import NotificationHost, NotificationService, NotificationSources, ReservedOutbox, TrustedChannels
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.ui26_connections import ConnectionService
from assisthub_core.core_protocol import CoreClient, CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, FencedAuthorityPort, Grant
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import event, material
from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings


class Source:
    active = True
    def observe(self):
        return {'configured':True,'authorized':True,'healthy':True,'target':'bot',
                'permissions':['receive'],'lifecycle_enabled':self.active}
    def activate(self, enabled):
        self.active = enabled


def process_core(root_string, control):
    root = Path(root_string); key = b'x'*32
    server = CoreServer(root/'db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',
        service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
    bindings = NativeEnterpriseIdentityBindings(server.services.material_authority,fence=server.notification_fence,store=server.store)
    server.services.install_native_enterprise_bindings(bindings)
    assert server.store.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui26_notification_native_bindings'").fetchone()
    server.store.conn.execute('INSERT INTO ui26_source_bindings VALUES (?,?,?,?,?,?)',('owner','secretary-school','wecom','bot',1,1))
    server.store.conn.commit()
    identity = {'authenticated':True,'principal':'owner','profile':'secretary-school','allowed_sessions':['session']}
    connections = ConnectionService(server.store,{('owner','secretary-school'):{'wecom':Source()}},
                                    {('owner','secretary-school'):{'wecom':{'receive','read','connect','disconnect'}}})
    service = NotificationService(server.store,ReservedOutbox(root/'spool',source='ui26'),
        NotificationSources(lambda path:{'session_id':'session','data':[{'id':'m','session_id':'session','content':'hello'}]},None),
        TrustedChannels(connections,{('owner','secretary-school'):{'channel':{'label':'c','to':'chat:test','binding_target':'bot'}}}))
    server.configure_native_notification(bindings,service,lambda binding,row:identity)
    server.services.bind_ui26('ui26_notifications',NotificationHost(service,lambda selector:identity,native_bindings=bindings).call)
    authority = FencedAuthorityPort(AuthoritySnapshot('owner',True,()),server.notification_fence)
    server.start(); control.send('ready')
    try:
        native = control.recv()
        bindings.register(native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=authority)
        control.send('registered')
        while True:
            cmd = control.recv()
            if cmd is None: break
            if isinstance(cmd,dict):
                if 'policy_active' in cmd:
                    old=authority.current(); authority.replace(AuthoritySnapshot('owner',cmd['policy_active'],old.grants)); control.send('policy_updated'); continue
                control.send(connections.action(identity,cmd)); continue
            grant = Grant('customer','owner','owner','notification',cmd,'notification.send',datetime.now(timezone.utc)+timedelta(hours=1),False)
            authority.replace(AuthoritySnapshot('owner',True,(grant,))); control.send('granted')
    finally:
        server.stop(); control.close()


class SeparateProcessTests(unittest.TestCase):
    def test_formal_schema_core_death_during_real_native_send(self):
        from assisthub_core.contracts import SCHEMA_VERSION
        self.assertEqual(SCHEMA_VERSION, 41, 'formal migration must be registered, fixture is insufficient')
        with tempfile.TemporaryDirectory(prefix='d03-corekill-') as tmp:
            root=Path(tmp); parent,child=multiprocessing.get_context('spawn').Pipe()
            proc=multiprocessing.get_context('spawn').Process(target=process_core,args=(str(root),child)); proc.start(); child.close()
            source = gateway = restarted = None
            def receive():
                self.assertTrue(parent.poll(10)); return parent.recv()
            env=dict(os.environ,ASSISTHUB_CORE_HOST_SOCKET=str(root/'host.sock'),
                     ASSISTHUB_CORE_SOCKET=str(root/'core.sock'),ASSISTHUB_DB_PATH=str(root/'db'),
                     ASSISTHUB_BLOB_DIR=str(root/'blobs'),PYTHONDONTWRITEBYTECODE='1')
            try:
                self.assertEqual(receive(),'ready')
                source=CoreSession(root/'host.sock').connect(); signer=TurnSigner(b'x'*32,owner='owner',chat='chat')
                challenge=source.material_authority('challenge',{}); payload={'challenge':challenge,'materials':[material()],'actions':['read']}
                native=source.material_authority('issue',{'payload':payload,'credential':signer.issue(event(),'material_issue',payload)})
                parent.send(native); self.assertEqual(receive(),'registered')
                request={'selector':native['selector'],'operation':'submit','payload':{'reference':{'session_id':'session','message_id':'m'},'channel_id':'channel','dedupe_key':'corekill','action':'notify'}}
                mid=CoreClient(root/'host.sock').call('ui26_notifications',request)['item']['outbox_id']
                parent.send(mid); self.assertEqual(receive(),'granted')
                code='''import asyncio,sys
from pathlib import Path
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
class A(FakeAdapter):
 async def _send_proactive_markdown(self,chat,content):
  Path(sys.argv[2]).write_text('started'); await asyncio.Event().wait()
asyncio.run(OutboxConsumer(sys.argv[1],lambda:A()).process_once())
'''
                gateway=subprocess.Popen([sys.executable,'-c',code,str(root/'spool'),str(root/'effect')],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                deadline=time.monotonic()+10
                while not (root/'effect').exists() and gateway.poll() is None and time.monotonic()<deadline: time.sleep(.05)
                self.assertTrue((root/'effect').exists(), 'real fake-adapter effect never began')
                proc.kill(); proc.join(10)
                import fcntl
                fd=os.open(str(root/'db')+'.notification-fence',os.O_RDWR)
                try:
                    with self.assertRaises(BlockingIOError): fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                finally: os.close(fd)
                gateway.kill(); gateway.wait(timeout=10); gateway=None
                restarted=subprocess.Popen([sys.executable,'-m','assisthub_core.server'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                deadline=time.monotonic()+10
                while time.monotonic()<deadline:
                    try: CoreClient(root/'host.sock',timeout=.2).call('ping'); break
                    except Exception: time.sleep(.05)
                else: self.fail('Core restart failed')
                retry='''import asyncio,json,sys
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
a=FakeAdapter(); asyncio.run(OutboxConsumer(sys.argv[1],lambda:a).process_once()); print(json.dumps(len(a.calls)))
'''
                result=subprocess.run([sys.executable,'-c',retry,str(root/'spool')],env=env,text=True,capture_output=True,check=True,timeout=10)
                self.assertEqual(json.loads(result.stdout),0)
                self.assertEqual(json.loads((root/'spool'/'failed'/(mid+'.receipt.json')).read_text())['status'],'delivery_unknown')
            finally:
                if source is not None: source.close()
                if gateway is not None and gateway.poll() is None: gateway.kill(); gateway.wait(timeout=10)
                if restarted is not None and restarted.poll() is None: restarted.terminate(); restarted.wait(timeout=10)
                if proc.is_alive(): proc.terminate(); proc.join(5)
                parent.close()

    def test_separate_core_source_holder_and_gateway_actual_reservation(self):
        with tempfile.TemporaryDirectory(prefix='d03-sep-') as tmp:
            root=Path(tmp); parent, child=multiprocessing.get_context('spawn').Pipe()
            proc=multiprocessing.get_context('spawn').Process(target=process_core,args=(str(root),child)); proc.start(); child.close()
            def recv():
                self.assertTrue(parent.poll(10), 'Core control timed out')
                return parent.recv()
            source = None
            try:
                self.assertEqual(recv(),'ready')
                source = CoreSession(root/'host.sock').connect(); signer=TurnSigner(b'x'*32,owner='owner',chat='chat')
                challenge=source.material_authority('challenge',{}); issue={'challenge':challenge,'materials':[material()],'actions':['read']}
                native=source.material_authority('issue',{'payload':issue,'credential':signer.issue(event(),'material_issue',issue)})
                parent.send(native); self.assertEqual(recv(),'registered')
                client=CoreClient(root/'host.sock'); request={'selector':native['selector'],'operation':'submit',
                    'payload':{'reference':{'session_id':'session','message_id':'m'},'channel_id':'channel','dedupe_key':'first','action':'notify'}}
                first=client.call('ui26_notifications',request); mid=first['item']['outbox_id']
                self.assertTrue(client.call('ui26_notifications',request)['replayed'])
                parent.send(mid); self.assertEqual(recv(),'granted')
                gateway = '''import asyncio,json,sys
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
a=FakeAdapter(); asyncio.run(OutboxConsumer(sys.argv[1],lambda:a).process_once()); print(json.dumps({'calls':len(a.calls)}))
'''
                env=dict(os.environ,ASSISTHUB_CORE_HOST_SOCKET=str(root/'host.sock'),PYTHONDONTWRITEBYTECODE='1')
                run=lambda:subprocess.run([sys.executable,'-c',gateway,str(root/'spool')],env=env,text=True,capture_output=True,check=True,timeout=10)
                self.assertEqual(json.loads(run().stdout)['calls'],1)
                hang = '''import asyncio,sys
from pathlib import Path
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
class A(FakeAdapter):
 async def _send_proactive_markdown(self,chat,content):
  Path(sys.argv[2]).write_text('started'); await asyncio.Event().wait()
asyncio.run(OutboxConsumer(sys.argv[1],lambda:A()).process_once())
'''
                # Replace the policy while the same kernel lease is held.
                # This uses another reserved message so UNKNOWN is never retried.
                request['payload']['dedupe_key']='policy-race'; policy_item=client.call('ui26_notifications',request)
                parent.send(policy_item['item']['outbox_id']); self.assertEqual(recv(),'granted')
                policy_gateway=subprocess.Popen([sys.executable,'-c',hang,str(root/'spool'),str(root/'policy-effect')],env=env,
                                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    deadline=time.monotonic()+10
                    while not (root/'policy-effect').exists() and policy_gateway.poll() is None and time.monotonic()<deadline:
                        time.sleep(.05)
                    self.assertTrue((root/'policy-effect').exists())
                    parent.send({'policy_active':False}); self.assertFalse(parent.poll(.2))
                finally:
                    policy_gateway.kill(); policy_gateway.wait(timeout=10)
                self.assertEqual(recv(),'policy_updated')
                self.assertEqual(json.loads(run().stdout)['calls'],0)
                self.assertEqual(json.loads((root/'spool'/'failed'/(policy_item['item']['outbox_id']+'.receipt.json')).read_text())['status'],'delivery_unknown')
                request['payload']['dedupe_key']='inactive-denied'
                self.assertIn('notification_error',client.call('ui26_notifications',request))
                parent.send({'policy_active':True}); self.assertEqual(recv(),'policy_updated')
                request['payload']['dedupe_key']='channel-race'; channel_item=client.call('ui26_notifications',request)
                parent.send(channel_item['item']['outbox_id']); self.assertEqual(recv(),'granted')
                channel_gateway=subprocess.Popen([sys.executable,'-c',hang,str(root/'spool'),str(root/'channel-effect')],env=env,
                                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    deadline=time.monotonic()+10
                    while not (root/'channel-effect').exists() and channel_gateway.poll() is None and time.monotonic()<deadline:
                        time.sleep(.05)
                    self.assertTrue((root/'channel-effect').exists())
                    parent.send({'source':'wecom','operation':'disconnect','request_key':'off','expected_version':1})
                    self.assertFalse(parent.poll(.2))
                finally:
                    channel_gateway.kill(); channel_gateway.wait(timeout=10)
                self.assertEqual(recv()['status'],'PASS')
                self.assertEqual(json.loads(run().stdout)['calls'],0)
                channel_receipt=json.loads((root/'spool'/'failed'/(channel_item['item']['outbox_id']+'.receipt.json')).read_text())
                self.assertEqual(channel_receipt['status'],'delivery_unknown')
                parent.send({'source':'wecom','operation':'connect','request_key':'on','expected_version':2})
                self.assertEqual(recv()['status'],'PASS')
                request['payload']['dedupe_key']='inflight'; second=client.call('ui26_notifications',request)
                parent.send(second['item']['outbox_id']); self.assertEqual(recv(),'granted')
                hanging=subprocess.Popen([sys.executable,'-c',hang,str(root/'spool'),str(root/'effect')],env=env,
                                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    deadline=time.monotonic()+10
                    while not (root/'effect').exists() and hanging.poll() is None and time.monotonic()<deadline:
                        time.sleep(.05)
                    self.assertTrue((root/'effect').exists(), 'fake effect did not start')
                    stop=event('stop-1','/stop'); stop_payload={'binding':native}; finished=threading.Event(); outcome=[]
                    def revoke():
                        try:
                            outcome.append(source.material_authority('revoke',{'payload':stop_payload,'credential':signer.issue(stop,'material_revoke',stop_payload)}))
                        finally: finished.set()
                    thread=threading.Thread(target=revoke,daemon=True); thread.start()
                    self.assertFalse(finished.wait(.2))
                finally:
                    hanging.kill(); hanging.wait(timeout=10)
                self.assertTrue(finished.wait(5)); thread.join()
                self.assertTrue(outcome[0]['revoked'])
                self.assertEqual(json.loads(run().stdout)['calls'],0)
                receipt=json.loads((root/'spool'/'failed'/(second['item']['outbox_id']+'.receipt.json')).read_text())
                self.assertEqual(receipt['status'],'delivery_unknown')
            finally:
                if source: source.close()
                if proc.is_alive():
                    parent.send(None); proc.join(10)
                if proc.is_alive(): proc.terminate(); proc.join(5)
                parent.close()
            self.assertEqual(proc.exitcode,0)


class ReservationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='d03-res-'); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.key = b'x'*32
        self.server = CoreServer(self.root/'db', self.root/'blobs', self.root/'core.sock',
            host_socket_path=self.root/'host.sock', service_scopes={},
            material_turn_verifier=TurnVerifier(self.key,owner='owner',chat='chat'))
        self.bindings = NativeEnterpriseIdentityBindings(self.server.services.material_authority,
            fence=self.server.notification_fence, store=self.server.store)
        self.server.services.install_native_enterprise_bindings(self.bindings)
        st = self.server.store
        self.assertIsNotNone(st.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui26_notification_native_bindings'").fetchone())
        st.conn.execute('INSERT INTO ui26_source_bindings VALUES (?,?,?,?,?,?)', ('owner','secretary-school','wecom','bot',1,1))
        st.conn.commit()
        self.identity = {'authenticated':True,'principal':'owner','profile':'secretary-school','allowed_sessions':['session']}
        connections = ConnectionService(st,{('owner','secretary-school'):{'wecom':Source()}},
            {('owner','secretary-school'):{'wecom':{'receive'}}})
        notifier = ReservedOutbox(self.root/'spool',source='ui26')
        service = NotificationService(st,notifier,
            NotificationSources(lambda path:{'session_id':'session','data':[{'id':'m','session_id':'session','content':'hello'}]},None),
            TrustedChannels(connections,{('owner','secretary-school'):{'channel':{'label':'c','to':'chat:test','binding_target':'bot'}}}))
        self.service = service
        self.server.configure_native_notification(self.bindings,service,lambda binding,row:self.identity)
        host = NotificationHost(service, lambda selector:self.identity, native_bindings=self.bindings)
        self.server.services.bind_ui26('ui26_notifications', host.call)
        self.server.start(); self.addCleanup(self.server.stop)
        self.source = CoreSession(self.root/'host.sock').connect(); self.addCleanup(self.source.close)
        challenge = self.source.material_authority('challenge',{})
        payload = {'challenge':challenge,'materials':[material()],'actions':['read']}
        signed = TurnSigner(self.key,owner='owner',chat='chat').issue(event(),'material_issue',payload)
        self.native = self.source.material_authority('issue',{'payload':payload,'credential':signed})
        self.authority = FencedAuthorityPort(AuthoritySnapshot('owner',True,()),self.server.notification_fence)
        self.bindings.register(self.native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=self.authority)
        self.payload = {'reference':{'session_id':'session','message_id':'m'},'channel_id':'channel','dedupe_key':'one','action':'notify'}
        self.client = CoreClient(self.root/'host.sock')

    def submit(self):
        return self.client.call('ui26_notifications', {'selector':self.native['selector'],'operation':'submit','payload':self.payload})

    def test_host_atomically_persists_binding_and_replays(self):
        original = self.service.notifier.publish
        def checked_publish(mid, *args, **kwargs):
            self.assertFalse(self.server.store.conn.in_transaction)
            self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_native_bindings WHERE outbox_id=?',(mid,)).fetchone()[0],1)
            return original(mid,*args,**kwargs)
        self.service.notifier.publish = checked_publish
        first = self.submit()
        self.assertFalse(first['replayed'])
        mid = first['item']['outbox_id']
        row = self.server.store.conn.execute('SELECT selector,customer,principal,session,generation FROM ui26_notification_native_bindings WHERE outbox_id=?',(mid,)).fetchone()
        self.assertEqual(tuple(row),(self.native['selector'],'customer','owner','session',1))
        self.assertTrue((self.root/'spool'/'new'/(mid+'.json')).is_file())
        self.assertTrue(self.submit()['replayed'])
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],1)

    def test_native_producer_to_real_policy_and_consumer(self):
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        first = self.submit(); mid = first['item']['outbox_id']
        grant = Grant('customer','owner','owner','notification',mid,'notification.send',
                      datetime.now(timezone.utc)+timedelta(hours=1),False)
        self.authority.replace(AuthoritySnapshot('owner',True,(grant,)))
        adapter = FakeAdapter()
        with patch.dict(os.environ, {'ASSISTHUB_CORE_HOST_SOCKET':str(self.root/'host.sock')}):
            asyncio.run(OutboxConsumer(self.root/'spool',lambda:adapter).process_once())
            asyncio.run(OutboxConsumer(self.root/'spool',lambda:adapter).process_once())
        self.assertEqual(len(adapter.calls),1)
        self.assertTrue((self.root/'spool'/'sent'/(mid+'.receipt.json')).exists())

    def test_physical_source_eof_after_effect_linearization_preserves_ack(self):
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        first=self.submit();mid=first['item']['outbox_id']
        grant=Grant('customer','owner','owner','notification',mid,'notification.send',
                    datetime.now(timezone.utc)+timedelta(hours=1),False)
        self.authority.replace(AuthoritySnapshot('owner',True,(grant,)))
        source=self.source
        class EofAfterSend(FakeAdapter):
            async def _send_proactive_markdown(self,chat,content):
                result=await super()._send_proactive_markdown(chat,content)
                source.close()  # physical EOF after the effect's authorization/entry
                return result
        adapter=EofAfterSend()
        with patch.dict(os.environ,{'ASSISTHUB_CORE_HOST_SOCKET':str(self.root/'host.sock')}):
            asyncio.run(OutboxConsumer(self.root/'spool',lambda:adapter).process_once())
        self.assertEqual(len(adapter.calls),1)
        receipt=json.loads((self.root/'spool'/'sent'/(mid+'.receipt.json')).read_text())
        self.assertEqual(receipt['status'],'sent')

    def test_substituted_source_and_envelope_denied_at_actual_consumer(self):
        from adapters.notify.outbox import atomic_json
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        first = self.submit(); mid = first['item']['outbox_id']
        grant = Grant('customer','owner','owner','notification',mid,'notification.send',
                      datetime.now(timezone.utc)+timedelta(hours=1),False)
        self.authority.replace(AuthoritySnapshot('owner',True,(grant,)))
        self.service.sources.hermes_get = lambda path:{'session_id':'session','data':[{'id':'m','session_id':'session','content':'substituted'}]}
        path = self.root/'spool'/'new'/(mid+'.json')
        message=json.loads(path.read_text()); message['body']['content']='substituted'
        atomic_json(self.root/'spool',path,message)
        before=self.server.store.conn.execute('SELECT intent FROM ui26_notifications WHERE outbox_id=?',(mid,)).fetchone()[0]
        adapter=FakeAdapter()
        with patch.dict(os.environ,{'ASSISTHUB_CORE_HOST_SOCKET':str(self.root/'host.sock')}):
            asyncio.run(OutboxConsumer(self.root/'spool',lambda:adapter).process_once())
        self.assertEqual(adapter.calls,[])
        self.assertEqual(self.server.store.conn.execute('SELECT intent FROM ui26_notifications WHERE outbox_id=?',(mid,)).fetchone()[0],before)
        receipt=json.loads((self.root/'spool'/'failed'/(mid+'.receipt.json')).read_text())
        self.assertEqual(receipt['status'],'rejected')
        self.assertNotIn('remote_receipt_id',receipt)
        self.assertFalse((self.root/'spool'/'sent'/(mid+'.receipt.json')).exists())
        projected=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':'query','payload':first['item']['notification_id']})['item']
        self.assertFalse(projected['delivered'])

    def test_missing_reserved_digest_fails_closed_without_backfill(self):
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        item=self.submit()['item']; mid=item['outbox_id']
        grant=Grant('customer','owner','owner','notification',mid,'notification.send',
                    datetime.now(timezone.utc)+timedelta(hours=1),False)
        self.authority.replace(AuthoritySnapshot('owner',True,(grant,)))
        row=self.server.store.conn.execute('SELECT intent FROM ui26_notifications WHERE outbox_id=?',(mid,)).fetchone()
        legacy=json.loads(row[0]); del legacy['source_sha256']; saved=json.dumps(legacy,sort_keys=True)
        with self.server.store._lock:
            self.server.store.conn.execute('UPDATE ui26_notifications SET intent=? WHERE outbox_id=?',(saved,mid))
            self.server.store.conn.commit()
        adapter=FakeAdapter()
        with patch.dict(os.environ,{'ASSISTHUB_CORE_HOST_SOCKET':str(self.root/'host.sock')}):
            asyncio.run(OutboxConsumer(self.root/'spool',lambda:adapter).process_once())
        self.assertEqual(adapter.calls,[])
        self.assertEqual(self.server.store.conn.execute('SELECT intent FROM ui26_notifications WHERE outbox_id=?',(mid,)).fetchone()[0],saved)
        self.assertEqual(json.loads((self.root/'spool'/'failed'/(mid+'.receipt.json')).read_text())['status'],'rejected')

    def test_bound_digest_enforced_in_inprocess_authority_too(self):
        from adapters.notify.ui26_notifications import NotificationDeliveryAuthority
        item=self.submit()['item']; mid=item['outbox_id']
        path=self.root/'spool'/'new'/(mid+'.json'); message=json.loads(path.read_text())
        self.service.sources.hermes_get=lambda path:{'session_id':'session','data':[{'id':'m','session_id':'session','content':'substituted'}]}
        message['body']['content']='substituted'
        with self.assertRaises(PermissionError):
            NotificationDeliveryAuthority(self.service,None)._check(mid,message,self.identity,{'principal':{'id':'owner'}})

    def test_revoked_selector_denies_all_reads_and_mark_read(self):
        item=self.submit()['item']; self.bindings.revoke(self.native['selector'])
        for op,payload in (('list',None),('channels',None),('query',item['notification_id']),('mark_read',item['notification_id'])):
            with self.subTest(op=op):
                response=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':op,'payload':payload})
                self.assertIn('notification_error',response)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_reads').fetchone()[0],0)

    def test_inactive_authority_denies_all_operations_then_reactivation(self):
        item=self.submit()['item']; mid=item['outbox_id']
        self.authority.replace(AuthoritySnapshot('owner',False,()))
        submit_payload=dict(self.payload,dedupe_key='inactive')
        original_intent=self.server.store.conn.execute('SELECT intent FROM ui26_notifications WHERE outbox_id=?',(mid,)).fetchone()[0]
        for op,value in (('list',None),('channels',None),('query',item['notification_id']),
                         ('mark_read',item['notification_id']),('submit',submit_payload)):
            with self.subTest(op=op):
                response=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':op,'payload':value})
                self.assertIn('notification_error',response)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],1)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_native_bindings').fetchone()[0],1)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_reads').fetchone()[0],0)
        self.assertEqual(self.server.store.conn.execute('SELECT intent FROM ui26_notifications WHERE outbox_id=?',(mid,)).fetchone()[0],original_intent)
        self.assertEqual([p.name for p in (self.root/'spool'/'new').iterdir()],[mid+'.json'])
        self.authority.replace(AuthoritySnapshot('owner',True,()))
        restored=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':'list','payload':None})
        self.assertEqual(restored['items'][0]['notification_id'],item['notification_id'])
        resumed=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':'submit','payload':dict(self.payload,dedupe_key='resumed')})
        self.assertFalse(resumed['replayed'])

    def test_missing_or_foreign_current_authority_denies(self):
        item=self.submit()['item']
        for snapshot in (None, AuthoritySnapshot('foreign',True,())):
            with self.subTest(snapshot=snapshot):
                self.authority.replace(snapshot)
                for op,value in (('list',None),('channels',None),('query',item['notification_id']),('mark_read',item['notification_id']),('submit',dict(self.payload,dedupe_key='other'))):
                    response=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':op,'payload':value})
                    self.assertIn('notification_error',response)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],1)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_reads').fetchone()[0],0)

    def test_authority_deactivation_waits_for_inflight_read(self):
        self.submit(); entered=threading.Event(); release=threading.Event(); changed=threading.Event(); responses=[]
        method=self.service.list
        def held(identity):
            entered.set()
            if not release.wait(5): raise RuntimeError('fixture_timeout')
            return method(identity)
        self.service.list=held
        def read(): responses.append(self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':'list','payload':None}))
        def deactivate():
            try: self.authority.replace(AuthoritySnapshot('owner',False,()))
            finally: changed.set()
        reader=threading.Thread(target=read,daemon=True); writer=threading.Thread(target=deactivate,daemon=True)
        try:
            reader.start(); self.assertTrue(entered.wait(5)); writer.start(); self.assertFalse(changed.wait(.2))
        finally:
            release.set(); reader.join(5); writer.join(5); self.service.list=method
        self.assertFalse(reader.is_alive()); self.assertFalse(writer.is_alive()); self.assertIn('items',responses[0])
        self.assertTrue(changed.is_set())
        after=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':'list','payload':None})
        self.assertIn('notification_error',after)

    def test_replaced_selector_denies_all_reads_and_mark_read(self):
        item=self.submit()['item']
        with CoreSession(self.root/'host.sock') as other:
            challenge=other.material_authority('challenge',{}); payload={'challenge':challenge,'materials':[material('request-2')],'actions':['read']}
            signed=TurnSigner(self.key,owner='owner',chat='chat').issue(event('request-2'),'material_issue',payload)
            new=other.material_authority('issue',{'payload':payload,'credential':signed})
            self.bindings.register(new,customer='customer',principal='owner',session='session',generation=2,role='owner',authority=self.authority)
            for op,value in (('list',None),('channels',None),('query',item['notification_id']),('mark_read',item['notification_id'])):
                with self.subTest(op=op):
                    response=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':op,'payload':value})
                    self.assertIn('notification_error',response)
            self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_reads').fetchone()[0],0)
            self.assertIn('items',self.client.call('ui26_notifications',{'selector':new['selector'],'operation':'list','payload':None}))

    def _race_revoke_with_operation(self, operation):
        item=self.submit()['item']; entered=threading.Event(); release=threading.Event()
        started=threading.Event(); revoked=threading.Event(); responses=[]; failures=[]
        method=getattr(self.service,operation)
        def held(*args):
            entered.set()
            if not release.wait(5): raise RuntimeError('fixture_timeout')
            return method(*args)
        setattr(self.service,operation,held)
        payload=None if operation=='list' else item['notification_id']
        def do_call():
            try:
                responses.append(self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':operation,'payload':payload}))
            except Exception as exc: failures.append(exc)
        def do_revoke():
            started.set()
            try: self.bindings.revoke(self.native['selector'])
            finally: revoked.set()
        reader=threading.Thread(target=do_call,daemon=True); revoker=threading.Thread(target=do_revoke,daemon=True)
        try:
            reader.start(); self.assertTrue(entered.wait(5)); revoker.start(); self.assertTrue(started.wait(5))
            self.assertFalse(revoked.wait(.2), 'revocation overtook an in-flight native operation')
        finally:
            release.set(); reader.join(5); revoker.join(5); setattr(self.service,operation,method)
        self.assertFalse(reader.is_alive()); self.assertFalse(revoker.is_alive()); self.assertFalse(failures)
        self.assertNotIn('notification_error',responses[0]); self.assertTrue(revoked.is_set())
        after=self.client.call('ui26_notifications',{'selector':self.native['selector'],'operation':operation,'payload':payload})
        self.assertIn('notification_error',after)
        count=self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_reads').fetchone()[0]
        self.assertEqual(count,1 if operation=='mark_read' else 0)

    def test_revoke_waits_for_inflight_list(self):
        self._race_revoke_with_operation('list')

    def test_revoke_waits_for_inflight_mark_read(self):
        self._race_revoke_with_operation('mark_read')

    def test_legacy_missing_binding_never_backfills(self):
        self.service.submit(self.identity,self.payload)
        result = self.submit()
        self.assertIn('notification_error',result)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],1)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_native_bindings').fetchone()[0],0)

    def test_native_profile_mismatch_is_denied(self):
        self.identity['profile'] = 'foreign-profile'
        self.assertEqual(self.submit()['notification_error']['code'],'native_identity_mismatch')
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)

    def test_replay_denies_source_content_and_native_switch(self):
        first = self.submit(); self.assertFalse(first['replayed'])
        get = self.service.sources.hermes_get
        self.service.sources.hermes_get = lambda path:{'session_id':'session','data':[{'id':'m','session_id':'session','content':'changed'}]}
        self.assertEqual(self.submit()['notification_error']['code'],'dedupe_conflict')
        self.service.sources.hermes_get = get
        with CoreSession(self.root/'host.sock') as other:
            challenge = other.material_authority('challenge',{})
            payload = {'challenge':challenge,'materials':[material('request-2')],'actions':['read']}
            signed = TurnSigner(self.key,owner='owner',chat='chat').issue(event('request-2'),'material_issue',payload)
            newer = other.material_authority('issue',{'payload':payload,'credential':signed})
            self.bindings.register(newer,customer='other-customer',principal='owner',session='session',generation=2,role='owner',authority=self.authority)
            result = self.client.call('ui26_notifications', {'selector':newer['selector'],'operation':'submit','payload':self.payload})
            self.assertEqual(result['notification_error']['code'],'native_binding_conflict')
            self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],1)

    def test_binding_insert_failure_rolls_back_reservation(self):
        self.server.store.conn.execute("CREATE TRIGGER fail_native BEFORE INSERT ON ui26_notification_native_bindings BEGIN SELECT RAISE(ABORT,'fixture'); END")
        response = self.submit()
        self.assertIn('notification_error',response)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notification_native_bindings').fetchone()[0],0)
        self.assertEqual(list((self.root/'spool'/'new').iterdir()),[])
