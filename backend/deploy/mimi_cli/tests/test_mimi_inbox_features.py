"""Actual App/Core HTTP and disposable native Hermes SessionDB; controlled events."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from assisthub_core.server import CoreServer
from deploy.mimi_cli.mimi_inbox_features import mount
from hermes_state import SessionDB
from server.app import create_server
from server.shared.ui26_host import create_application

ROOT=Path(__file__).resolve().parents[4]/'frontend'


class InboxHTTP(unittest.TestCase):
    def test_real_session_http_persistence_and_scope(self):
        with tempfile.TemporaryDirectory(prefix='mi-',dir='/tmp') as tmp:
            root=Path(tmp); native=SessionDB(root/'native.db')
            native.create_session('s1','api_server',user_id='owner',profile_name='default')
            mid=str(native.append_message('s1','assistant','Actual native owned message'))
            mid2=str(native.append_message('s1','assistant','Second native message'))
            state={'active':True,'seat':True,'session':True,'principal':'owner'}
            def identity(selector):
                if not state['active'] or selector != 'live-owner':return None
                return dict(authenticated=True,principal=state['principal'],profile='default',allowed_sessions=['s1'] if state['session'] else [],allowed_seats=['c1'] if state['seat'] else [])
            def message(facts,ref):
                if set(ref) != {'session_id','message_id'}: return None
                session=native.get_session(ref['session_id'])
                if not session or session.get('user_id')!='owner' or session.get('profile_name')!='default':return None
                item=next((m for m in native.get_messages(ref['session_id']) if str(m['id'])==ref['message_id']),None)
                if item is None:return None
                return dict(principal='owner',profile='default',session_id='s1',seat_id='c1',message_id=str(item['id']),event_id=str(item['id']),title=item['content'],content=item['content'])
            events={kind:{'e1':dict(principal='owner',profile='default',session_id='s1',seat_id='c1',event_id='e1',title=kind+' event',content=kind+' completed')} for kind in ('task','approval','routine')}
            readers={'message':message,**{kind:(lambda facts,ref,k=kind:events[k].get(ref['event_id'])) for kind in events}}
            callbacks={};unsub=[];lock=threading.RLock()
            def subscribe(kind):
                def register(cb):
                    callbacks[kind]=cb
                    def close(): unsub.append(kind);callbacks.pop(kind,None)
                    return close
                return register
            def start():
                core=CoreServer(root/'core.db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock');core.start()
                app=create_application(core.services,root=ROOT,identity_for=identity,verify_session=lambda _: 'live-owner',native_for=lambda _:None,selectors={('owner','default'):'live-owner'})
                pub,cleanup=mount(app,store=core.store,current_identity=identity,selector='live-owner',readers=readers,subscriptions={'routine':subscribe('routine')},fence=lambda:lock)
                server=create_server(app,port=0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                return core,server,thread,pub,cleanup
            def stop(x):
                x[1].shutdown();x[1].server_close();x[2].join();x[4]();x[0].stop()
            def request(x,path,body=None):
                raw=json.dumps(body).encode() if body is not None else None
                req=Request('http://127.0.0.1:%s%s'%(x[1].server_port,path),data=raw,headers={'Content-Type':'application/json'} if raw else {})
                try:r=urlopen(req,timeout=10)
                except HTTPError as e:r=e
                with r:return r.status,json.loads(r.read())
            x=start()
            try:
                code,channels=request(x,'/api/features/notifications/channels');self.assertEqual(code,200);self.assertEqual(channels['channels'][0]['channel_id'],'mimi-workspace')
                payload={'reference':{'session_id':'s1','message_id':mid},'channel_id':'mimi-workspace','dedupe_key':'msg-1','action':'notify'}
                code,first=request(x,'/api/features/notifications/send',payload);self.assertEqual(code,200)
                item=first['item'];nid=item['notification_id'];self.assertEqual(item['status'],'local_available');self.assertFalse(item['delivered']);self.assertIsNone(item['os_displayed'])
                self.assertTrue(request(x,'/api/features/notifications/send',payload)[1]['replayed'])
                same={**payload,'dedupe_key':'different-request'}
                self.assertTrue(request(x,'/api/features/notifications/send',same)[1]['replayed'])
                conflict={**payload,'reference':{'session_id':'s1','message_id':mid2}}
                self.assertEqual(request(x,'/api/features/notifications/send',conflict)[0],409)
                self.assertEqual(request(x,'/api/features/notifications/items/'+nid+'/read',{})[1]['item']['read_at'] is not None,True)
                for kind in ('task','approval','routine'):
                    response=x[3][kind]('e1');self.assertFalse(response['replayed']);self.assertTrue(x[3][kind]('e1')['replayed'])
                self.assertTrue(callbacks['routine']('e1')['replayed'])
                self.assertEqual(len(request(x,'/api/features/notifications/items')[1]['items']),4)
                old=events['task'].pop('e1')
                self.assertEqual(len(request(x,'/api/features/notifications/items')[1]['items']),3)
                events['task']['e1']={**old,'principal':'other'}
                with self.assertRaises(ValueError):x[3]['task']('e1')
                events['task']['e1']=old
                state['seat']=False
                self.assertEqual(request(x,'/api/features/notifications/items')[1]['items'],[])
                self.assertEqual(request(x,'/api/features/notifications/items/'+nid+'/read',{})[0],403)
                with self.assertRaises(ValueError):x[3]['task']('e1')
                state['seat']=True;state['session']=False
                self.assertEqual(request(x,'/api/features/notifications/items')[1]['items'],[])
                state['session']=True;state['principal']='other'
                self.assertEqual(request(x,'/api/features/notifications/items')[0],401)
                state['principal']='owner';state['active']=False
                self.assertEqual(request(x,'/api/features/notifications/items')[0],401)
                state['active']=True
            finally:stop(x)
            self.assertEqual(unsub,['routine']);self.assertFalse(callbacks)
            x=start()
            try:
                items=request(x,'/api/features/notifications/items')[1]['items'];self.assertEqual(len(items),4)
                self.assertTrue(next(i for i in items if i['notification_id']==nid)['read_at'])
                self.assertTrue(request(x,'/api/features/notifications/send',payload)[1]['replayed'])
            finally:stop(x);native.close()


class RemoteCompatibility(unittest.TestCase):
    def test_explicit_remote_uses_its_own_receipts(self):
        from deploy.mimi_cli.mimi_inbox_features import CombinedInbox
        class Local:
            def _current(self, identity): return identity
            def channels(self, identity): return {'channels':[{'channel_id':'mimi-workspace','label':'local'}]}
            def list(self, identity): return {'items':[]}
        class Remote:
            def channels(self, identity): return {'channels':[{'channel_id':'wecom','label':'remote'}]}
            def list(self, identity): return {'items':[{'notification_id':'remote-1','status':'sent','delivered':False}]}
            def submit(self, identity, payload, **kwargs): return {'remote':payload['channel_id']}
            def mark_read(self, identity, nid): return {'remote_id':nid}
        combined=CombinedInbox(Local(),Remote()); identity={'authenticated':True}
        self.assertEqual([x['channel_id'] for x in combined.channels(identity)['channels']],['mimi-workspace','wecom'])
        self.assertFalse(combined.list(identity)['items'][0]['delivered'])
        self.assertEqual(combined.submit(identity,{'channel_id':'wecom'}),{'remote':'wecom'})
        self.assertEqual(combined.mark_read(identity,'remote-1'),{'remote_id':'remote-1'})


class C1InboxHTTP(unittest.TestCase):
    def test_actual_c1_native_http_restart_and_revoke(self):
        from assisthub_core.ui26_profiles import NativeReadback
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        from deploy.mimi_cli.mimi_inbox_features import mount_c1
        with tempfile.TemporaryDirectory(prefix='c1in-',dir='/tmp') as tmp:
            root=Path(tmp); native=SessionDB(root/'native.db'); port=object()
            state={'seat':True}
            def identity(selector):
                return dict(authenticated=True,principal='owner',profile='default',allowed_seats=['mimi'] if state['seat'] else []) if selector=='live-owner' else None
            def start(routine_binding=None, routine_provider=None):
                core=CoreServer(root/'core.db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock');core.start()
                profile=dict(bindings={'mimi':'default'},config_revision='1',native_port=port,clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)
                app=create_application(core.services,root=ROOT,identity_for=identity,verify_session=lambda _: 'live-owner',native_for=lambda _:None,selectors={('owner','default'):'live-owner'},profile_config={'scopes':{('owner','default'):profile}},routine_bindings=[routine_binding] if routine_binding else (),routine_providers={'hermes':routine_provider} if routine_provider else {})
                app.services['ui26.task_core'].stores[('owner','default')]=core.store
                from deploy.hermes.patch_hermes_approval import ApprovalAuthority
                approval=ApprovalAuthority(core.store,approve=lambda *a:{'status':'accepted'},stop=lambda run:{'status':'stopping'})
                approval.bind_action('write',lambda args:{'receipt_id':'controlled'})
                app.services['approval']=approval
                owner=C1NativeSessionOwnership(app.services['mimi_profiles'],native,'owner','default')
                previous=app.services.get('notifications')
                cleanup=mount_c1(app,ownership=owner,selector='live-owner')
                server=create_server(app,port=0); thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                return core,app,server,thread,cleanup,previous
            def stop(x):
                x[2].shutdown();x[2].server_close();x[3].join();x[4]();x[0].stop()
            def req(x,path,body=None):
                raw=None if body is None else json.dumps(body).encode()
                request=Request('http://127.0.0.1:%s%s'%(x[2].server_port,path),data=raw,headers={'Content-Type':'application/json'} if raw is not None else {})
                try: response=urlopen(request,timeout=5)
                except HTTPError as error: response=error
                with response:return response.status,json.load(response)
            x=start()
            try:
                svc=x[1].services['mimi_profiles'].services[('owner','default')]
                reserved=svc.reserve('mimi','route');attempt=svc.mark_native_attempt(port,reserved['route_id'],reserved['revision'])
                route=svc.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
                sid=route['native_sid'];native.create_session(sid,'api_server',user_id='owner',profile_name='default')
                mid=str(native.append_message(sid,'assistant','Original content'))
                payload=dict(reference=dict(session_id=sid,message_id=mid),channel_id='mimi-workspace',dedupe_key='r1',action='notify')
                code,result=req(x,'/api/features/notifications/send',payload);self.assertEqual(code,200,result)
                nid=result['item']['notification_id'];self.assertFalse(result['item']['delivered']);self.assertIsNone(result['item']['remote_receipt_id'])
                self.assertTrue(req(x,'/api/features/notifications/send',payload)[1]['replayed'])
                self.assertTrue(req(x,'/api/features/notifications/send',{**payload,'dedupe_key':'r2'})[1]['replayed'])
                other=str(native.append_message(sid,'user','Other content'))
                self.assertEqual(req(x,'/api/features/notifications/send',{**payload,'reference':{'session_id':sid,'message_id':other}})[0],409)
                self.assertEqual(req(x,'/api/features/notifications/items/'+nid+'/read',{})[0],200)
                native._execute_write(lambda c:c.execute('UPDATE messages SET content=? WHERE id=?',('Updated content',int(mid))))
                item=req(x,'/api/features/notifications/items')[1]['items'][0]
                self.assertEqual(item['content'],'Updated content');self.assertIsNotNone(item['read_at'])
                state['seat']=False
                self.assertEqual(req(x,'/api/features/notifications/items')[1]['items'],[])
                self.assertEqual(req(x,'/api/features/notifications/items/'+nid+'/read',{})[0],403)
                state['seat']=True
                self.assertEqual(req(x,'/api/features/notifications/send',{**payload,'reference':{'session_id':'other','message_id':mid}})[0],403)
                taskpath='/api/features/mimi_tasks/commands/'
                legacy=x[0].store.command('record_task',{'title':'Unbound old task','request_key':'legacy'})
                code,_=req(x,taskpath+'complete_task',{'task_id':legacy['task']['task_id'],'request_key':'legacy-done','expected_version':1})
                self.assertEqual(code,403)
                code,_=req(x,taskpath+'record_task',{'title':'Wrong session','request_key':'wrong','session_id':'other'})
                self.assertEqual(code,403)
                code,task=req(x,taskpath+'record_task',{'title':'Real task','request_key':'task-1','session_id':sid})
                self.assertEqual(code,200,task);self.assertTrue(task['applied']);tid=task['task']['task_id']
                code,replay=req(x,taskpath+'record_task',{'title':'Real task','request_key':'task-1','session_id':sid})
                self.assertEqual(code,200,replay);self.assertFalse(replay['applied'])
                items=req(x,'/api/features/notifications/items')[1]['items']
                self.assertEqual(len(items),2);self.assertTrue(any(i['title']=='Real task' for i in items))
                code,done=req(x,taskpath+'complete_task',{'task_id':tid,'request_key':'task-done','expected_version':task['task']['version']})
                self.assertEqual(code,200,done);self.assertTrue(done['applied'])
                items=req(x,'/api/features/notifications/items')[1]['items']
                self.assertEqual(len(items),3);self.assertEqual(sum('done' in i['content'] for i in items),2)
                from adapters.notify.ui26_notifications import NotificationError
                local=x[1].services['notifications'].local;publish=local.publish
                def fail_delivery(*args): raise NotificationError('source_unavailable',503)
                local.publish=fail_delivery
                code,updated=req(x,taskpath+'reopen_task',{'task_id':tid,'request_key':'task-reopen','expected_version':done['task']['version']})
                self.assertEqual(code,200,updated);self.assertTrue(updated['applied']);local.publish=publish
                self.assertEqual(len(req(x,'/api/features/notifications/items')[1]['items']),3)
            finally:stop(x)
            x=start()
            try:
                items=req(x,'/api/features/notifications/items')[1]['items'];self.assertEqual(len(items),4);message=next(i for i in items if i['notification_id']==nid);self.assertEqual(message['content'],'Updated content');self.assertIsNotNone(message['read_at']);self.assertEqual(sum(i['title']=='Real task' and 'open' in i['content'] for i in items),3)
                self.assertTrue(req(x,'/api/features/notifications/send',payload)[1]['replayed'])
                changed=x[0].store.command('update_task',{'task_id':tid,'title':'Direct Store update','request_key':'direct','expected_version':updated['task']['version']})
                self.assertTrue(changed['applied'])
                items=req(x,'/api/features/notifications/items')[1]['items']
                self.assertEqual(len(items),5);self.assertEqual(sum(i['title']=='Direct Store update' for i in items),4)
                approval=x[1].services['approval'];auth=x[1].services['ui26.identity_for']('live-owner')
                approval.register_pending(auth,approval_id='a1',request_id='q1',session_id=sid,run_id='run1',summary='Real approval',allowed_choices=['once','deny'],deadline=2000000000,action_kind='write',action_args={})
                items=req(x,'/api/features/notifications/items')[1]['items']
                self.assertEqual(sum(i['title']=='Real approval' for i in items),1)
                code,decision=req(x,'/api/features/approval/items/a1/decision',{'session_id':sid,'run_id':'run1','request_id':'q1','request_key':'decision','expected_version':1,'choice':'deny'})
                self.assertEqual(code,200,decision)
                items=req(x,'/api/features/notifications/items')[1]['items']
                self.assertTrue(all('denied' in i['content'] for i in items if i['title']=='Real approval'))
                from deploy.hermes.ui26_routines import HermesJobs
                from deploy.hermes.ui26_routines_hook import NativeResults
                from datetime import datetime, timezone
                output=root/'cron'/'output';jobdir=output/'job1';jobdir.mkdir(parents=True,exist_ok=True)
                artifact=jobdir/'2026-11-05_10-00-00.md';artifact.write_text('Routine actual result')
                native_results=NativeResults(output.resolve());ref=native_results.reference('job1',artifact.resolve())
                routines=x[1].services['routines_guard']
                routines.bindings[('hermes','job1')]=dict(provider='hermes',job_id='job1',principals=['owner'],profile='default',session_id=sid,seat_id='mimi',name='Real routine',timezone='UTC')
                routines.providers['hermes']=HermesJobs(lambda *a,**k:None,native_results)
                from unittest.mock import patch
                stamp=datetime.now(timezone.utc)
                with patch.object(routines,'_enqueue_terminal_locked',side_effect=RuntimeError('injected pending failure')):
                    with self.assertRaisesRegex(RuntimeError,'injected pending failure'):
                        routines.record_terminal('hermes','job1','fault','succeeded',stamp,ref)
                with x[0].store._lock:
                    self.assertIsNone(x[0].store.conn.execute("SELECT 1 FROM ui26_routine_runs WHERE run_id='fault'").fetchone())
                    self.assertIsNone(x[0].store.conn.execute("SELECT 1 FROM mimi_inbox_routine_pending WHERE run_id='fault'").fetchone())
                    # Reproduce a pre-fix persisted terminal row with no pending.
                    x[0].store.conn.execute('INSERT INTO ui26_routine_runs VALUES (?,?,?,?,?,?)',('hermes','job1','legacy',stamp.isoformat(),'succeeded',ref))
                    history_state=routines._load(('hermes','job1'));history_state['native_history']={'complete':True,'native_completed':0};routines._save(('hermes','job1'),history_state)
                self.assertFalse(routines.record_terminal('hermes','job1','legacy','succeeded',stamp,ref))
                with x[0].store._lock:
                    self.assertFalse(routines._load(('hermes','job1'))['native_history']['complete'])
                    history_state=routines._load(('hermes','job1'));history_state['native_history']['complete']=True;routines._save(('hermes','job1'),history_state)
                self.assertFalse(routines.record_terminal('hermes','job1','legacy','succeeded',stamp,ref))
                with x[0].store._lock:
                    self.assertTrue(routines._load(('hermes','job1'))['native_history']['complete'])
                self.assertEqual(sum(i['title']=='Real routine' for i in req(x,'/api/features/notifications/items')[1]['items']),1)
                self.assertTrue(routines.record_terminal('hermes','job1','run1','succeeded',stamp,ref))
                items=req(x,'/api/features/notifications/items')[1]['items']
                routine=next(i for i in items if i['title']=='Real routine')
                self.assertIn('Routine actual result',routine['content'])
                routines.bindings[('hermes','job1')]['seat_id']='other'
                self.assertFalse(any(i['title']=='Real routine' for i in req(x,'/api/features/notifications/items')[1]['items']))
                routines.bindings[('hermes','job1')]['seat_id']='mimi'
                binding=dict(routines.bindings[('hermes','job1')]); provider=routines.providers['hermes']
                x[4]()
                with x[0].store._lock:
                    before=x[0].store.conn.execute('SELECT COUNT(*) FROM mimi_local_inbox').fetchone()[0]
                approval.register_pending(auth,approval_id='a2',request_id='q2',session_id=sid,run_id='run2',summary='Offline approval',allowed_choices=['deny'],deadline=2000000000,action_kind='write',action_args={})
                routines.record_terminal('hermes','job1','run2','succeeded',datetime.now(timezone.utc),ref)
                with x[0].store._lock:
                    self.assertEqual(x[0].store.conn.execute('SELECT COUNT(*) FROM mimi_local_inbox').fetchone()[0],before)
                    self.assertEqual(x[0].store.conn.execute('SELECT COUNT(*) FROM mimi_inbox_approval_pending WHERE delivered=0').fetchone()[0],1)
                    self.assertEqual(x[0].store.conn.execute('SELECT COUNT(*) FROM mimi_inbox_routine_pending WHERE delivered=0').fetchone()[0],1)
                stop(x);x=start(binding,provider)
                items=req(x,'/api/features/notifications/items')[1]['items']
                self.assertEqual(sum(i['title']=='Offline approval' for i in items),1)
                self.assertEqual(sum(i['title']=='Real routine' for i in items),3)
                svc=x[1].services['mimi_profiles'].services[('owner','default')]
                second=svc.reserve('mimi','route-2');a2=svc.mark_native_attempt(port,second['route_id'],second['revision'])
                second=svc.complete_native(port,NativeReadback(a2['route_id'],a2['attempt_id'],a2['native_sid'],'default','created'),a2['revision'])
                code,_=req(x,taskpath+'record_task',{'title':'Ambiguous','request_key':'ambiguous'})
                self.assertEqual(code,400)
                svc.revoke(port,second['route_id'],second['revision'])
                entered=threading.Event(); release=threading.Event(); revoked=threading.Event(); errors=[]
                native_read=native._read_all
                def paused_read(sql,args=()):
                    if 'JOIN sessions' in sql:
                        entered.set()
                        if not release.wait(5): raise RuntimeError('test timeout')
                    return native_read(sql,args)
                native._read_all=paused_read
                def read_inbox():
                    try: req(x,'/api/features/notifications/items')
                    except BaseException as error: errors.append(error)
                def revoke():
                    try:
                        svc.revoke(port,route['route_id'],route['revision']); revoked.set()
                    except BaseException as error: errors.append(error)
                reader=threading.Thread(target=read_inbox); reader.start(); self.assertTrue(entered.wait(3))
                revoker=threading.Thread(target=revoke); revoker.start()
                self.assertFalse(revoked.wait(.1)); release.set(); reader.join(5); revoker.join(5)
                native._read_all=native_read
                self.assertFalse(reader.is_alive()); self.assertFalse(revoker.is_alive()); self.assertEqual(errors,[]); self.assertTrue(revoked.is_set())
                self.assertEqual(req(x,'/api/features/notifications/items')[1]['items'],[])
                # A historical source-only row cannot be re-attributed after C1 revoke.
                stamp=datetime.now(timezone.utc)
                with x[0].store._lock:
                    x[0].store.conn.execute('INSERT INTO ui26_routine_runs VALUES (?,?,?,?,?,?)',('hermes','job1','revoked-legacy',stamp.isoformat(),'succeeded',ref))
                self.assertFalse(x[1].services['routines_guard'].record_terminal('hermes','job1','revoked-legacy','succeeded',stamp,ref))
                with x[0].store._lock:
                    self.assertIsNone(x[0].store.conn.execute("SELECT 1 FROM mimi_inbox_routine_pending WHERE run_id='revoked-legacy'").fetchone())
                self.assertEqual(req(x,'/api/features/notifications/items')[1]['items'],[])
                self.assertIn(req(x,'/api/features/notifications/items/'+nid+'/read',{})[0],(403,404))
                self.assertEqual(req(x,'/api/features/notifications/send',payload)[0],403)
                x[4]()
                self.assertIs(x[1].services.get('notifications'),x[5])
                self.assertFalse(getattr(x[1].services['ui26.task_core'],'_c1_inbox_enabled',False))
                from assisthub_core.core_protocol import CoreClient
                from server.features.mimi_tasks.adapter import TasksAdapter, SocketCoreTasks
                x[1].services['mimi_tasks']=TasksAdapter(SocketCoreTasks({('owner','default'):CoreClient(x[0].socket_path)}))
                with self.assertRaisesRegex(ValueError,'c1_task_same_store_provenance_required'):
                    mount_c1(x[1],ownership=C1NativeSessionOwnership(x[1].services['mimi_profiles'],native,'owner','default'),selector='live-owner')
            finally:stop(x);native.close()
