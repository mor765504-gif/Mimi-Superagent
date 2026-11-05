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
