"""Current native binding and owner-only watch over real Core IPC."""
import tempfile
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from assisthub_core.core_protocol import CoreClient, CoreError, CoreSession, CoreUnavailable, EnterpriseWatchClient
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, FencedAuthorityPort, Grant
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import event, material
from deploy.mimi_cli.enterprise_service import EnterpriseService


class EnterpriseWatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='d03-watch-')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name); self.root = root; self.key = b'x'*32
        self.server = CoreServer(root/'db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',
            service_scopes={}, material_turn_verifier=TurnVerifier(self.key,owner='owner',chat='chat'))
        self.bindings = self.server.install_native_enterprise_bindings()
        self.service=EnterpriseService(self.server.store,self.bindings.session_context).bind(self.server.services)
        self.server.start(); self.stopped=False; self.addCleanup(self.stop_server)
        self.source = CoreSession(root/'host.sock').connect(); self.addCleanup(self.source.close)
        challenge=self.source.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[material()],'actions':['read']}
        signer=TurnSigner(self.key,owner='owner',chat='chat')
        self.native=self.source.material_authority('issue',{'payload':payload,'credential':signer.issue(event(),'material_issue',payload)})
        grant=Grant('customer','owner','owner','enterprise','context','read',datetime.now(timezone.utc)+timedelta(minutes=10),False)
        self.authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,(grant,)),self.server.notification_fence)
        self.bindings.register(self.native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=self.authority)

    def stop_server(self):
        if not self.stopped:
            self.stopped=True
            self.server.stop()

    def watch(self):
        client=EnterpriseWatchClient(self.root/'host.sock',self.native['selector'],timeout=3)
        self.addCleanup(client.close)
        self.assertEqual(client.next_frame()['sequence'],0)
        return client

    def wait_empty(self):
        deadline=time.monotonic()+3
        while self.bindings._watches and time.monotonic()<deadline:
            time.sleep(.02)
        self.assertFalse(self.bindings._watches)

    def test_optional_revision_recovery_operations_decode(self):
        from assisthub_core.core_protocol import EnterpriseWatchClient
        context=CoreClient(self.root/'host.sock').enterprise_access(self.native['selector'])
        self.assertNotIn('revision_status',context['operations'])
        self.assertNotIn('revision_resume',context['operations'])
        self.service.finance_key=lambda customer,document:customer+':'+document
        self.service.finance_revision_selector=lambda cells:[]
        self.service.finance_recovery_resolver=lambda **kwargs:None
        client=EnterpriseWatchClient(self.root/'host.sock',self.native['selector'],timeout=3)
        try:
            frame=client.next_frame()
            self.assertEqual(frame['context']['operations']['revision_status'],'available')
            self.assertEqual(frame['context']['operations']['revision_resume'],'available')
        finally:client.close()

    def test_generation_from_held_source(self):
        self.assertEqual(CoreClient(self.root/'host.sock').enterprise_access(self.native['selector'])['generation'],1)

    def test_watch_snapshot_then_authority_change(self):
        client=EnterpriseWatchClient(self.root/'host.sock',self.native['selector'],timeout=3)
        self.addCleanup(client.close)
        frame=client.next_frame()
        self.assertEqual((frame['type'],frame['sequence'],frame['context']['generation']),('snapshot',0,1))
        self.authority.replace(AuthoritySnapshot('owner',False,()))
        frame=client.next_frame()
        self.assertEqual((frame['type'],frame['sequence'],frame['reason']),('invalidate',1,'authority_changed'))

    def test_public_denied_source_eof_and_disconnect_cleanup(self):
        with self.assertRaises(CoreError) as error:
            CoreClient(self.root/'core.sock').call('enterprise_watch',
                {'selector':self.native['selector'],'operation':'subscribe','args':{}})
        self.assertEqual(error.exception.code,'SERVICE_REJECTED')
        disconnected=self.watch(); disconnected.close(); self.wait_empty()
        client=self.watch(); self.source.close()
        self.assertEqual(client.next_frame()['reason'],'source_eof')
        self.wait_empty()

    def test_binding_replace_has_one_terminal_no_new_identity(self):
        client=self.watch()
        second=CoreSession(self.root/'host.sock').connect(); self.addCleanup(second.close)
        challenge=second.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[material('request-2')],'actions':['read']}
        signer=TurnSigner(self.key,owner='owner',chat='chat')
        native=second.material_authority('issue',{'payload':payload,'credential':signer.issue(event('request-2'),'material_issue',payload)})
        self.bindings.register(native,customer='customer',principal='owner',session='session',generation=2,role='owner',authority=self.authority)
        frame=client.next_frame()
        self.assertEqual(set(frame),{'version','type','stream_epoch','sequence','reason'})
        self.assertEqual(frame['reason'],'binding_changed')
        with self.assertRaises(CoreUnavailable): client.next_frame()
        with self.assertRaises(CoreError): CoreClient(self.root/'host.sock').enterprise_access(self.native['selector'])
        self.assertEqual(CoreClient(self.root/'host.sock').enterprise_access(native['selector'])['generation'],2)

    def test_expiry_revoke_and_stop(self):
        grant=Grant('customer','owner','owner','enterprise','context','read',datetime.now(timezone.utc)+timedelta(seconds=.35),False)
        self.authority.replace(AuthoritySnapshot('owner',True,(grant,)))
        client=self.watch(); self.assertEqual(client.next_frame()['reason'],'expired')
        grant=Grant('customer','owner','owner','enterprise','context','read',datetime.now(timezone.utc)+timedelta(minutes=10),False)
        self.authority.replace(AuthoritySnapshot('owner',True,(grant,)))
        client=self.watch(); self.bindings.revoke(self.native['selector'])
        self.assertEqual(client.next_frame()['reason'],'revoked')

    def test_signed_stop_and_server_close(self):
        client=self.watch(); stop=event('stop-1','/stop'); payload={'binding':self.native}
        signer=TurnSigner(self.key,owner='owner',chat='chat')
        self.source.material_authority('revoke',{'payload':payload,'credential':signer.issue(stop,'material_revoke',payload)})
        self.assertEqual(client.next_frame()['reason'],'stopped')

    def test_server_close_unblocks_waiting_client(self):
        client=self.watch(); self.stop_server()
        self.assertEqual(client.next_frame()['reason'],'server_closing')

    def test_subscriber_without_read_does_not_hold_fence(self):
        sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM); self.addCleanup(sock.close)
        sock.connect(str(self.root/'host.sock'))
        request={'v':'1','id':'slow','op':'enterprise_watch','args':{'selector':self.native['selector'],'operation':'subscribe','args':{}}}
        sock.sendall((json.dumps(request)+'\n').encode())
        deadline=time.monotonic()+3
        while not self.bindings._watches and time.monotonic()<deadline: time.sleep(.01)
        self.assertTrue(self.bindings._watches)
        done=threading.Event()
        def replace():
            self.authority.replace(AuthoritySnapshot('owner',False,())); done.set()
        thread=threading.Thread(target=replace); thread.start()
        self.assertTrue(done.wait(2),'socket reader held shared fence')
        thread.join(2)

    def test_blocked_snapshot_socket_write_does_not_hold_fence(self):
        entered,release,done=threading.Event(),threading.Event(),threading.Event()
        original=socket.socket.sendall
        def blocked(connection, data, *args, **kwargs):
            if b'"type":"snapshot"' in data:
                entered.set()
                if not release.wait(5): raise TimeoutError('test socket barrier timed out')
            return original(connection,data,*args,**kwargs)
        with patch.object(socket.socket,'sendall',blocked):
            client=EnterpriseWatchClient(self.root/'host.sock',self.native['selector'],timeout=5)
            self.addCleanup(client.close)
            self.assertTrue(entered.wait(3))
            def replace():
                self.authority.replace(AuthoritySnapshot('owner',False,()));done.set()
            thread=threading.Thread(target=replace);thread.start()
            try:self.assertTrue(done.wait(2),'blocked socket write held the shared fence')
            finally:release.set()
            thread.join(3)
            self.assertEqual(client.next_frame()['type'],'snapshot')
            self.assertEqual(client.next_frame()['reason'],'authority_changed')

    def test_server_closes_stream_after_terminal_frame(self):
        sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.addCleanup(sock.close)
        sock.settimeout(3);sock.connect(str(self.root/'host.sock'))
        request={'v':'1','id':'raw','op':'enterprise_watch','args':{'selector':self.native['selector'],'operation':'subscribe','args':{}}}
        sock.sendall((json.dumps(request)+'\n').encode())
        stream=sock.makefile('rb');self.addCleanup(stream.close)
        self.assertEqual(json.loads(stream.readline())['result']['type'],'snapshot')
        self.authority.replace(AuthoritySnapshot('owner',False,()))
        self.assertEqual(json.loads(stream.readline())['result']['type'],'invalidate')
        self.assertEqual(stream.read(1),b'')

    def test_actual_separate_client_process_observes_invalidation(self):
        code='''import sys
from assisthub_core.core_protocol import EnterpriseWatchClient
c=EnterpriseWatchClient(sys.argv[1],sys.argv[2],timeout=5)
print(c.next_frame()['context']['generation'],flush=True)
print(c.next_frame()['reason'],flush=True)
'''
        env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
        proc=subprocess.Popen([sys.executable,'-B','-c',code,str(self.root/'host.sock'),self.native['selector']],
                              env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            self.assertEqual(proc.stdout.readline().strip(),'1')
            self.authority.replace(AuthoritySnapshot('owner',False,()))
            stdout,stderr=proc.communicate(timeout=5)
            self.assertEqual(proc.returncode,0,stderr)
            self.assertEqual(stdout.strip(),'authority_changed')
        finally:
            if proc.poll() is None: proc.kill(); proc.wait(timeout=5)

    def test_malformed_frame_and_sequence_fail_closed(self):
        path=self.root/'fake.sock'
        listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);listener.bind(str(path));listener.listen(1)
        def serve():
            connection,_=listener.accept()
            with connection:
                request=json.loads(connection.recv(65536))
                frame={'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'x','sequence':1,'reason':'revoked'}
                connection.sendall((json.dumps({'v':'1','id':request['id'],'ok':True,'result':frame,'error':None})+'\n').encode())
            listener.close()
        thread=threading.Thread(target=serve); thread.start()
        client=EnterpriseWatchClient(path,'selector',timeout=3)
        with self.assertRaises(CoreUnavailable): client.next_frame()
        thread.join(3)

    def test_close_interrupts_blocked_next_frame(self):
        client=self.watch(); done=threading.Event(); errors=[]
        def read():
            try:client.next_frame()
            except CoreUnavailable as exc:errors.append(exc)
            finally:done.set()
        thread=threading.Thread(target=read); thread.start()
        client.close()
        self.assertTrue(done.wait(3)); thread.join(3)
        self.assertEqual(len(errors),1)
        self.wait_empty()

    def test_terminal_gap_and_extra_identity_are_rejected(self):
        context=CoreClient(self.root/'host.sock').enterprise_access(self.native['selector'])
        for index,terminal in enumerate((
                {'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'epoch','sequence':2,'reason':'revoked'},
                {'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'epoch','sequence':1,'reason':'revoked','customer_id':'leaked'})):
            with self.subTest(terminal=terminal):
                path=self.root/('fake-%s.sock'%index)
                listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);listener.bind(str(path));listener.listen(1)
                def serve():
                    connection,_=listener.accept()
                    with connection:
                        request=json.loads(connection.recv(65536))
                        for frame in ({'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'epoch','sequence':0,'context':context},terminal):
                            connection.sendall((json.dumps({'v':'1','id':request['id'],'ok':True,'result':frame,'error':None})+'\n').encode())
                    listener.close()
                thread=threading.Thread(target=serve);thread.start()
                client=EnterpriseWatchClient(path,'selector',timeout=3)
                self.assertEqual(client.next_frame()['sequence'],0)
                with self.assertRaises(CoreUnavailable):client.next_frame()
                thread.join(3)

    def test_generation_outside_safe_range_rejected(self):
        second=CoreSession(self.root/'host.sock').connect(); self.addCleanup(second.close)
        challenge=second.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[material('request-2')],'actions':['read']}
        signer=TurnSigner(self.key,owner='owner',chat='chat')
        native=second.material_authority('issue',{'payload':payload,'credential':signer.issue(event('request-2'),'material_issue',payload)})
        self.bindings.register(native,customer='customer',principal='owner',session='session',generation=9007199254740992,role='owner',authority=self.authority)
        with self.assertRaises(CoreError): CoreClient(self.root/'host.sock').enterprise_access(native['selector'])
        client=EnterpriseWatchClient(self.root/'host.sock',native['selector'],timeout=3)
        with self.assertRaises(CoreUnavailable): client.next_frame()

    def test_atomic_snapshot_and_replacement_race(self):
        second=CoreSession(self.root/'host.sock').connect(); self.addCleanup(second.close)
        challenge=second.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[material('request-2')],'actions':['read']}
        signer=TurnSigner(self.key,owner='owner',chat='chat')
        native=second.material_authority('issue',{'payload':payload,'credential':signer.issue(event('request-2'),'material_issue',payload)})
        entered,release,completed=threading.Event(),threading.Event(),threading.Event()
        original=self.service.read_context
        def paused(request):
            result=original(request); entered.set()
            if not release.wait(5): raise RuntimeError('test barrier timeout')
            return result
        self.service.read_context=paused
        client=EnterpriseWatchClient(self.root/'host.sock',self.native['selector'],timeout=5); self.addCleanup(client.close)
        frames=[]
        reader=threading.Thread(target=lambda:frames.append(client.next_frame()));reader.start()
        self.assertTrue(entered.wait(3))
        def replace():
            self.bindings.register(native,customer='customer',principal='owner',session='session',generation=2,role='owner',authority=self.authority)
            completed.set()
        writer=threading.Thread(target=replace); writer.start()
        try:
            self.assertFalse(completed.wait(.2),'replacement crossed snapshot fence')
        finally:
            release.set()
        reader.join(5);writer.join(5)
        self.assertTrue(completed.is_set())
        self.assertEqual(frames[0]['context']['generation'],1)
        self.assertEqual(client.next_frame()['reason'],'binding_changed')

    def test_processing_expiry_and_signed_revoke(self):
        principal={k:self.native[k] for k in ('owner','chat','profile','task')}
        principal['host']='synthetic-host'
        binding={'contract':'MM-PROCESS/1','principal':principal,'material_ref':material(),
                 'operation':'parse_document','arguments_sha256':hashlib.sha256(b'fixture').hexdigest(),
                 'attempt_id':'attempt','store_epoch':'epoch'}
        approval=event('approval','Approve processing')
        payload={'binding':binding,'allowed_actions':['release'],
                 'consent':{'kind':'explicit_processing_approval','event_id':'approval','action':'parse_document'}}
        signer=TurnSigner(self.key,owner='owner',chat='chat',clock=lambda:time.time()-298)
        grant=CoreClient(self.root/'host.sock').material_authority('processing_begin',
            {'binding':binding,'envelope':{'payload':payload,'credential':signer.issue(approval,'processing_issue',payload)}})
        client=self.watch()
        self.assertEqual(client.next_frame()['reason'],'expired')
        signer=TurnSigner(self.key,owner='owner',chat='chat')
        approval=event('approval-2','Approve processing')
        payload['consent']['event_id']='approval-2'
        grant=CoreClient(self.root/'host.sock').material_authority('processing_begin',
            {'binding':binding,'envelope':{'payload':payload,'credential':signer.issue(approval,'processing_issue',payload)}})
        client=self.watch()
        payload={'ticket':grant['ticket'],'binding':binding}
        stop=event('stop-processing','/stop')
        self.source.material_authority('processing_revoke',{'payload':payload,'credential':signer.issue(stop,'processing_revoke',payload)})
        self.assertEqual(client.next_frame()['reason'],'authority_changed')

    def test_subscription_capacity_and_policy_denial(self):
        watches=[]
        try:
            for _ in range(128): watches.append(self.service.open_watch(self.native['selector']))
            with self.assertRaises(Exception): self.service.open_watch(self.native['selector'])
        finally:
            for watch in watches: watch.close()
        self.assertFalse(self.bindings._watches)
        self.authority.replace(AuthoritySnapshot('owner',False,()))
        client=EnterpriseWatchClient(self.root/'host.sock',self.native['selector'],timeout=3)
        with self.assertRaises(CoreUnavailable): client.next_frame()
