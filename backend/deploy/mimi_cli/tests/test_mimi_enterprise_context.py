"""HTTP/Core/C1 context integration; SessionDB source supplied by test environment."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid
from types import SimpleNamespace
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from assisthub_core.server import CoreServer
from assisthub_core.tools.authority import HostIdentity
from assisthub_core.ui26_profiles import NativeReadback
from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
from server.shared.ui26_host import create_application
from server.app import create_server


class ContextHTTPTest(unittest.TestCase):
    def test_context_source_watch(self):
        path=os.environ.get('MIMI_TEST_NATIVE_SOURCE')
        if not path: self.skipTest('native SessionDB source not supplied')
        sys.path.insert(0,path)
        from hermes_state import SessionDB
        self.addCleanup(lambda:sys.path.remove(path))
        with tempfile.TemporaryDirectory(prefix='mctx-',dir='/private/tmp') as td:
            root=Path(td); account=str(uuid.uuid4()); enterprise=MimiEnterprise(root,'owner','default',account)
            core=CoreServer(root/'core.db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',material_turn_verifier=enterprise.material_turn_verifier)
            enterprise.bind_core(core); core.start()
            native=SessionDB(root/'native.db')
            identity=HostIdentity('owner','default',account,'shared',1); port=object()
            kernel=SimpleNamespace(runner=SimpleNamespace(_session_db=native))
            core.services.material_staging_dir=str(root/'stage'); (root/'stage').mkdir(mode=0o700)
            live_identity=[identity]
            options=enterprise.application_options(kernel,None,lambda:live_identity[0])
            ui=Path(__file__).resolve().parents[4]/'frontend'
            profile=dict(bindings={'mimi':'default'},config_revision='1',native_port=port,
                         clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)
            app=create_application(core.services,root=ui,identity_for=lambda s:dict(authenticated=True,principal='owner',profile='default') if s=='live-owner' else None,
                verify_session=lambda r:'live-owner' if r.headers.get('Cookie')=='ui26_session=local-test-password' else None,
                native_for=lambda _:None,selectors={('owner','default'):'live-owner'},
                profile_config=dict(scopes={('owner','default'):profile}),
                materials=dict(registry_root=root/'materials',allowed_mimes=['application/pdf']),**options)
            enterprise.bind_application(app)
            app.services['local_login']=lambda value:value=='local-test-password'
            svc=app.services['mimi_profiles'].services[('owner','default')]
            reservation=svc.reserve('mimi','test'); attempt=svc.mark_native_attempt(port,reservation['route_id'],reservation['revision'])
            route=svc.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
            sid=route['native_sid']; native.create_session(sid,'api_server')
            @app.route('POST','/api/features/context_test/user_message')
            def user_message(request):
                if request.json != {'session_id':sid,'message':'Show my finance context'}:
                    raise ValueError('unexpected user message')
                with enterprise.ownership.hold(request.auth,sid):
                    mid=native.append_message(sid,'user',request.json['message'])
                return {'message_id':str(mid)}
            http=create_server(app,0); browser_state={}
            base_handler=http.RequestHandlerClass
            class BrowserFixture(base_handler):
                def do_GET(self):
                    if self.path != '/finance-browser-test': return super().do_GET()
                    page='''<!doctype html><body id="result">pending<script>
                    (async()=>{try {const login=await fetch('/api/local-login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:'local-test-password'})});
                    const context=await fetch('/api/features/enterprise_access/context');
                    const answer=await fetch('/api/features/enterprise_finance/answer',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question:'show sourced facts',revision:REVISION})});
                    const result=await answer.json(); document.body.textContent=(login.ok&&context.ok&&answer.ok&&result.payload.citations.length&&result.payload.answer.includes('12.50'))?'BROWSER_PASS':'BROWSER_FAIL';
                    }catch(e){document.body.textContent='BROWSER_FAIL';}})();</script></body>'''.replace('REVISION',json.dumps(browser_state.get('revision')))
                    self.send_bytes(200,page.encode(),'text/html; charset=utf-8')
            http.RequestHandlerClass=BrowserFixture
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            def request(path,body=None,auth=True):
                req=Request('http://127.0.0.1:'+str(http.server_port)+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json',**({'Cookie':'ui26_session=local-test-password'} if auth else {})})
                try:
                    with urlopen(req,timeout=10) as res:return res.status,json.load(res)
                except HTTPError as e:return e.code,json.load(e)
            try:
                login=Request('http://127.0.0.1:'+str(http.server_port)+'/api/local-login',data=json.dumps({'password':'local-test-password'}).encode(),headers={'Content-Type':'application/json','Origin':'http://127.0.0.1:'+str(http.server_port)})
                with urlopen(login,timeout=10) as response:
                    self.assertEqual(response.status,200)
                    self.assertIn('ui26_session=local-test-password',response.headers['Set-Cookie'])
                base='/api/features/enterprise_access'
                self.assertEqual(request(base+'/context',auth=False)[0],401)
                message_status,message=request('/api/features/context_test/user_message',{'session_id':sid,'message':'Show my finance context'})
                self.assertEqual(message_status,200); mid=message['message_id']
                self.assertEqual(request(base+'/activate',{'session_id':'foreign','event_id':str(mid)})[0],403)
                self.assertEqual(request(base+'/activate',{'session_id':sid,'event_id':str(mid)})[0],200)
                code,ctx=request(base+'/context'); self.assertEqual(code,200);self.assertEqual(ctx['customer_id'],account);self.assertEqual(ctx['session_id'],sid)
                code,watch=request(base+'/watch/open',{});self.assertEqual(code,200)
                payload={k:watch[k] for k in ('watch_id','stream_epoch','sequence')}
                self.assertEqual(request(base+'/watch/close',payload)[0],200)
                self.assertEqual(request(base+'/context')[0],200)
                import base64, io
                from reportlab.pdfgen import canvas
                buffer=io.BytesIO(); pdf=canvas.Canvas(buffer,pagesize=(300,300))
                for i,(label,value) in enumerate([('USD millions FY 2025','Value'),('Revenue','12.50'),('Costs','4.00'),('Assets','7.00'),('Equity','8.00'),('Profit','3.00')]):
                    pdf.drawString(30,260-i*28,label);pdf.drawString(200,260-i*28,value)
                pdf.save()
                code,uploaded=request('/api/features/attachments/upload',dict(session_id=sid,request_key='upload1',original_name='statement.pdf',declared_mime='application/pdf',content_base64=base64.b64encode(buffer.getvalue()).decode()))
                self.assertEqual(code,200,uploaded);self.assertEqual(uploaded['status'],'registered',uploaded)
                fbase='/api/features/enterprise_finance/import'
                code,prepared=request(fbase+'/prepare',dict(upload_key='upload1',request_key='import1',pages=[1]));self.assertEqual(code,200,prepared)
                rid=prepared['payload']['request_id']
                self.assertEqual(request(fbase+'/prepare',dict(upload_key='upload1',request_key='import1',pages=[2]))[0],409)
                with core.store._lock:self.assertEqual(core.store.conn.execute("SELECT count(*) FROM source_events WHERE kind='finance_import_intent'").fetchone()[0],1)
                for op in ('approve_read','approve_processing'):
                    code,result=request(fbase+'/'+op,dict(request_id=rid));self.assertEqual(code,200,(op,result))
                code,result=request(fbase+'/commit',dict(request_id=rid));self.assertEqual(code,200,('commit',result))
                self.assertEqual(result['payload']['state'],'COMPLETE',result)
                with core.store._lock:
                    self.assertEqual(core.store.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0],1)
                code,read=request('/api/features/enterprise_finance/revision',dict(document_id=result['payload']['document_id'],revision=result['payload']['revision']))
                self.assertEqual(code,200,read)
                self.assertEqual(request('/api/features/enterprise_finance/revision',dict(document_id='upload-foreign',revision=result['payload']['revision']))[0],403)
                code,answer=request('/api/features/enterprise_finance/answer',dict(question='show sourced facts',revision=result['payload']['revision']))
                self.assertEqual(code,200,answer);self.assertTrue(answer['payload']['citations']);self.assertIn('12.50',answer['payload']['answer'])
                browser_state['revision']=result['payload']['revision']
                import subprocess
                browser=subprocess.run(['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','--headless=new','--disable-gpu','--no-first-run','--disable-background-networking','--user-data-dir='+str(root/'chrome'),'--virtual-time-budget=5000','--dump-dom','http://127.0.0.1:'+str(http.server_port)+'/finance-browser-test'],capture_output=True,text=True,timeout=30)
                self.assertEqual(browser.returncode,0);self.assertIn('BROWSER_PASS',browser.stdout)
                self.assertEqual(request(base+'/activate',{'session_id':sid,'event_id':str(mid)})[0],200)
                code,uploaded2=request('/api/features/attachments/upload',dict(session_id=sid,request_key='upload2',original_name='pending.pdf',declared_mime='application/pdf',content_base64=base64.b64encode(buffer.getvalue()).decode()))
                self.assertEqual(code,200,uploaded2);self.assertEqual(uploaded2['status'],'registered')
                code,pending=request(fbase+'/prepare',dict(upload_key='upload2',request_key='import2',pages=[1]));self.assertEqual(code,200,pending)
                pending_id=pending['payload']['request_id']
                for op in ('approve_read','approve_processing'):
                    code,pending=request(fbase+'/'+op,dict(request_id=pending_id));self.assertEqual(code,200,pending)
                self.assertEqual(pending['payload']['state'],'APPROVED')
                code,old_watch=request(base+'/watch/open',{}); self.assertEqual(code,200)
                old_watch_args={k:old_watch[k] for k in ('watch_id','stream_epoch','sequence')}
                import time
                previous=enterprise._native['selector']
                with core.services.material_authority.lock:
                    core.services.material_authority.grants[previous]['ui26_native']['deadline']=time.monotonic()-1
                self.assertEqual(request(base+'/context')[0],403)
                before=enterprise._authority.current()
                self.assertEqual(request(fbase+'/prepare',dict(upload_key='upload1',request_key='expired',pages=[1]))[0],403)
                self.assertEqual(enterprise._authority.current(),before)
                self.assertEqual(request(base+'/activate',{'session_id':sid,'event_id':str(mid)})[0],200)
                self.assertNotEqual(previous,enterprise._native['selector'])
                self.assertEqual(request(base+'/context')[0],200)
                self.assertEqual(request(base+'/watch/poll',old_watch_args)[1]['type'],'invalidate')
                code,rebound=request(fbase+'/status',dict(upload_key='upload1',request_key='import1',pages=[1]));self.assertEqual(code,200,rebound)
                self.assertEqual(rebound['payload']['state'],'UNKNOWN'); new_rid=rebound['payload']['request_id']
                for op in ('approve_read','approve_processing','status'):
                    code,recovered=request(fbase+'/'+op,dict(request_id=new_rid));self.assertEqual(code,200,(op,recovered))
                self.assertEqual(recovered['payload']['state'],'COMPLETE');self.assertEqual(recovered['payload']['revision'],result['payload']['revision'])
                self.assertIn(pending_id,enterprise._retired_imports)
                self.assertEqual(request(base+'/activate',{'session_id':sid,'event_id':str(mid)})[0],200)
                code,pending=request(fbase+'/status',dict(upload_key='upload2',request_key='import2',pages=[1]));self.assertEqual(code,200,pending)
                pending_id2=pending['payload']['request_id']
                for op in ('approve_read','approve_processing','commit'):
                    code,pending=request(fbase+'/'+op,dict(request_id=pending_id2));self.assertEqual(code,200,(op,pending))
                self.assertEqual(pending['payload']['state'],'COMPLETE')
                with core.store._lock:
                    self.assertEqual(core.store.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0],2)
                code,recovered_answer=request('/api/features/enterprise_finance/answer',dict(question='show sourced facts',revision=pending['payload']['revision']))
                self.assertEqual(code,200,recovered_answer);self.assertTrue(recovered_answer['payload']['citations'])
                code,catalog=request('/api/features/enterprise_finance/materials');self.assertEqual(code,200,catalog)
                first=next(item for item in catalog['payload'] if item['document_id']==result['payload']['document_id'])
                self.assertEqual(first['reauthorize'],dict(upload_key='upload1',request_key='import1',pages=[1]))
                code,rebind=request(fbase+'/status',first['reauthorize']);self.assertEqual(code,200,rebind)
                rid_a=rebind['payload']['request_id']
                for op in ('approve_read','approve_processing','status'):
                    code,rebind=request(fbase+'/'+op,dict(request_id=rid_a));self.assertEqual(code,200,(op,rebind))
                self.assertEqual(rebind['payload']['revision'],result['payload']['revision'])
                code,again=request('/api/features/enterprise_finance/revision',dict(document_id=result['payload']['document_id'],revision=result['payload']['revision']));self.assertEqual(code,200,again)
                with core.store._lock:self.assertEqual(core.store.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0],2)
                missing=io.BytesIO();pdf=canvas.Canvas(missing,pagesize=(300,300))
                for i,(label,value) in enumerate([('millions FY 2025','Value'),('Revenue','12.50'),('Costs','4.00'),('Assets','7.00'),('Equity','8.00'),('Profit','3.00')]):pdf.drawString(30,260-i*28,label);pdf.drawString(200,260-i*28,value)
                pdf.save();code,amb=request('/api/features/attachments/upload',dict(session_id=sid,request_key='ambiguous',original_name='ambiguous.pdf',declared_mime='application/pdf',content_base64=base64.b64encode(missing.getvalue()).decode()))
                self.assertEqual(code,200,amb);self.assertEqual(amb['status'],'registered')
                code,amb=request(fbase+'/prepare',dict(upload_key='ambiguous',request_key='ambiguous-intent',pages=[1]));self.assertEqual(code,200,amb);amb_id=amb['payload']['request_id']
                for op in ('approve_read','approve_processing'):
                    code,amb=request(fbase+'/'+op,dict(request_id=amb_id));self.assertEqual(code,200,(op,amb))
                code,amb=request(fbase+'/commit',dict(request_id=amb_id));self.assertEqual(code,422,amb)
                self.assertEqual(amb['error']['code'],'FINANCE_METADATA_NEEDS_INPUT')
                with core.store._lock:self.assertEqual(core.store.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0],2)
                # Real approved commit held in preflight: concurrent renewal
                # must wait, then recovery must return the same single receipt.
                code,upload3=request('/api/features/attachments/upload',dict(session_id=sid,request_key='inflight',original_name='inflight.pdf',declared_mime='application/pdf',content_base64=base64.b64encode(buffer.getvalue()).decode()));self.assertEqual(code,200,upload3)
                code,flight=request(fbase+'/prepare',dict(upload_key='inflight',request_key='inflight-intent',pages=[1]));self.assertEqual(code,200,flight);flight_id=flight['payload']['request_id']
                for op in ('approve_read','approve_processing'):
                    code,flight=request(fbase+'/'+op,dict(request_id=flight_id));self.assertEqual(code,200,(op,flight))
                from unittest.mock import patch
                from deploy.mimi_cli import mimi_enterprise_finance as finance_module
                entered_commit=threading.Event();release_commit=threading.Event();renewed_commit=threading.Event();flight_results=[]
                real_preflight=finance_module.preflight_metadata
                def held_preflight(*args):
                    entered_commit.set()
                    if not release_commit.wait(5):raise RuntimeError('test timeout')
                    return real_preflight(*args)
                def commit_request():flight_results.append(('commit',request(fbase+'/commit',dict(request_id=flight_id))))
                def renew_during_commit():
                    flight_results.append(('renew',request(base+'/activate',{'session_id':sid,'event_id':str(mid)})));renewed_commit.set()
                with patch.object(finance_module,'preflight_metadata',held_preflight):
                    committing=threading.Thread(target=commit_request);committing.start();self.assertTrue(entered_commit.wait(5))
                    renewing=threading.Thread(target=renew_during_commit);renewing.start();self.assertFalse(renewed_commit.wait(.15))
                    release_commit.set();committing.join(15);renewing.join(15)
                self.assertFalse(committing.is_alive());self.assertFalse(renewing.is_alive())
                flight_map=dict(flight_results);self.assertEqual(flight_map['commit'][0],200,flight_map);self.assertEqual(flight_map['renew'][0],200,flight_map)
                flight_revision=flight_map['commit'][1]['payload']['revision']
                code,flight=request(fbase+'/status',dict(upload_key='inflight',request_key='inflight-intent',pages=[1]));self.assertEqual(code,200,flight);flight_id=flight['payload']['request_id']
                for op in ('approve_read','approve_processing','status'):
                    code,flight=request(fbase+'/'+op,dict(request_id=flight_id));self.assertEqual(code,200,(op,flight))
                self.assertEqual(flight['payload']['revision'],flight_revision)
                with core.store._lock:self.assertEqual(core.store.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0],3)
                # The same activation used by idle renewal must wait for an
                # already admitted finance operation to release its lifecycle lock.
                from unittest.mock import patch
                from server.features.enterprise_finance.feature import HostFinance
                entered=threading.Event(); release=threading.Event(); renewal_done=threading.Event(); concurrent=[]
                original_call=HostFinance.call
                def delayed(host,operation,args,auth):
                    if operation=='list_materials':
                        entered.set()
                        if not release.wait(5): raise RuntimeError('test timeout')
                    return original_call(host,operation,args,auth)
                def list_request():concurrent.append(('list',request('/api/features/enterprise_finance/materials')[0]))
                def renew_request():
                    concurrent.append(('renew',request(base+'/activate',{'session_id':sid,'event_id':str(mid)})[0]));renewal_done.set()
                with patch.object(HostFinance,'call',delayed):
                    first_thread=threading.Thread(target=list_request);first_thread.start();self.assertTrue(entered.wait(5))
                    renewal_thread=threading.Thread(target=renew_request);renewal_thread.start();self.assertFalse(renewal_done.wait(.15))
                    release.set();first_thread.join(10);renewal_thread.join(10)
                self.assertFalse(first_thread.is_alive());self.assertFalse(renewal_thread.is_alive())
                self.assertEqual(dict(concurrent),{'list':200,'renew':200})
                # An explicit document revoke remains denied and absent even
                # across a later same-generation activation.
                from dataclasses import replace
                from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
                revoked_doc=result['payload']['document_id']; snapshot=enterprise._authority.current()
                revoked=tuple(replace(g,revoked=True) if (g.object_kind,g.object_id,g.action)==('financial_document',revoked_doc,'read') else g for g in snapshot.grants)
                enterprise._authority.replace(AuthoritySnapshot('owner',True,revoked))
                code,visible=request('/api/features/enterprise_finance/materials');self.assertEqual(code,200,visible)
                self.assertNotIn(revoked_doc,[item['document_id'] for item in visible['payload']])
                self.assertEqual(request(fbase+'/status',dict(upload_key='upload1',request_key='import1',pages=[1]))[0],403)
                self.assertEqual(request(base+'/activate',{'session_id':sid,'event_id':str(mid)})[0],200)
                self.assertTrue(any(g.revoked for g in enterprise._authority.current().grants if (g.object_kind,g.object_id,g.action)==('financial_document',revoked_doc,'read')))
                live_identity[0]=HostIdentity('other','default',account,'shared',1)
                self.assertEqual(request(base+'/context')[0],403)
                live_identity[0]=identity
                svc.revoke(port,route['route_id'],route['revision'])
                self.assertEqual(request(base+'/context')[0],403)
                self.assertNotEqual(request(base+'/activate',{'session_id':sid,'event_id':str(mid)})[0],200)
            finally:
                enterprise.close();http.shutdown();http.server_close();thread.join();native.close();core.stop()
