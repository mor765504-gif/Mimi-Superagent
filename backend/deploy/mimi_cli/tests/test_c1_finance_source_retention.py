"""Finance receipt retains only its exact consumed original after draft cancellation."""
import json, os, sys, tempfile, threading, unittest, uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from assisthub_core.server import CoreServer
from assisthub_core.tools.authority import HostIdentity
from assisthub_core.ui26_profiles import NativeReadback
from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
from server.shared.ui26_host import create_application
from server.app import create_server


class FinanceSourceRetentionTest(unittest.TestCase):
    def test_accepted_finance_cancel_keeps_exact_original(self):
        for revoked_action in (None,'read','write','export'):
            with self.subTest(revoked_action=revoked_action):
                self._exercise_recovery(revoked_action)

    def _exercise_recovery(self, revoked_action):
        path=os.environ.get('MIMI_TEST_NATIVE_SOURCE')
        if not path: self.skipTest('native SessionDB source not supplied')
        sys.path.insert(0,path)
        self.addCleanup(lambda:sys.path.remove(path))
        from hermes_state import SessionDB
        CurrentEnterprise=MimiEnterprise
        c0_source=os.environ.get('MIMI_C0_ENTERPRISE_SOURCE')
        if c0_source is not None:
            import importlib.util
            c0=Path(c0_source)
            if not c0.is_absolute() or not c0.is_file():
                raise ValueError('MIMI_C0_ENTERPRISE_SOURCE must be an absolute file path')
            spec=importlib.util.spec_from_file_location('deploy.mimi_cli._c0_finance_identity_check',c0)
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            CurrentEnterprise=module.MimiEnterprise
        if c0_source is None and not callable(getattr(CurrentEnterprise,'_import_operations',None)):
            self.skipTest('component MimiEnterprise lacks current _import_operations; set MIMI_C0_ENTERPRISE_SOURCE to the absolute current C0 class')
        with tempfile.TemporaryDirectory(prefix='mctx-',dir='/private/tmp') as td:
            root=Path(td); account=str(uuid.uuid4()); enterprise=CurrentEnterprise(root,'owner','default',account)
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
            from adapters.multimodal.ui26_materials import mount_c1_materials
            raw_materials=app.services['attachments']
            material_mount = mount_c1_materials(app, ownership=enterprise.ownership, materials=raw_materials)
            finance_port=app.services['enterprise.finance_import_port']
            self.assertIs(finance_port.materials,app.services['attachments'])
            states=CurrentEnterprise._import_operations(enterprise)
            self.assertEqual('available',states['import_prepare'])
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
                for operation in ('import_prepare','import_status','import_approve_read','import_approve_processing','import_commit'):
                    self.assertEqual('available',ctx['operations'][operation],(operation,ctx['operations']))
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
                before=enterprise._authority.current()
                code,pending=request(fbase+'/status',dict(upload_key='upload1',request_key='import1',pages=[1]))
                self.assertEqual(code,200,pending); self.assertEqual(pending['payload']['request_id'],rid)
                self.assertEqual(pending['payload']['state'],'AWAITING_READ')
                self.assertEqual(before,enterprise._authority.current())
                for bad in (dict(upload_key='upload1',request_key='not-prepared',pages=[1]),
                            dict(upload_key='upload1',request_key='import1',pages=[2])):
                    self.assertGreaterEqual(request(fbase+'/status',bad)[0],400)
                    self.assertEqual(before,enterprise._authority.current())
                with core.store._lock:
                    self.assertEqual(core.store.conn.execute("SELECT count(*) FROM source_events WHERE kind='finance_import_intent'").fetchone()[0],1)
                code,read_approved=request(fbase+'/approve_read',dict(request_id=rid));self.assertEqual(code,200,read_approved)
                before=enterprise._authority.current()
                code,pending=request(fbase+'/status',dict(upload_key='upload1',request_key='import1',pages=[1]))
                self.assertEqual(code,200,pending);self.assertEqual(pending['payload']['state'],'AWAITING_PROCESSING')
                self.assertEqual(before,enterprise._authority.current())
                for op in ('approve_processing',):
                    code,result=request(fbase+'/'+op,dict(request_id=rid));self.assertEqual(code,200,(op,result))
                code,result=request(fbase+'/commit',dict(request_id=rid));self.assertEqual(code,200,('commit',result))
                self.assertEqual(result['payload']['state'],'COMPLETE',result)
                code,cancelled=request('/api/features/attachments/cancel',dict(session_id=sid,request_key='upload1'))
                self.assertEqual(code,200,cancelled); self.assertEqual(cancelled['status'],'cancelled')
                code,after=request('/api/features/attachments/lookup?session_id='+sid+'&request_key=upload1')
                self.assertEqual(code,200,after); self.assertEqual(after['status'],'registered')
                self.assertEqual(after['material_ref'],uploaded['material_ref'])
                code,original=request('/api/features/attachments/original?session_id='+sid+'&request_key=upload1')
                self.assertEqual(code,200,original); self.assertEqual(original['material_ref'],uploaded['material_ref'])
                self.assertEqual(base64.b64decode(original['content_base64']),buffer.getvalue())
                code,unconsumed=request('/api/features/attachments/upload',dict(session_id=sid,request_key='unconsumed',original_name='pending.pdf',declared_mime='application/pdf',content_base64=base64.b64encode(buffer.getvalue()).decode()))
                self.assertEqual(code,200,unconsumed)
                code,cancelled=request('/api/features/attachments/cancel',dict(session_id=sid,request_key='unconsumed'))
                self.assertEqual(code,200); self.assertEqual(cancelled['status'],'cancelled')
                self.assertGreaterEqual(request('/api/features/attachments/original?session_id='+sid+'&request_key=unconsumed')[0],400)
                code,status_result=request(fbase+'/status',dict(request_id=rid))
                self.assertEqual(code,200,status_result)
                self.assertEqual(status_result['payload']['state'],'COMPLETE')
                # Reproduce a previously cancelled durable source; this must
                # not be silently revived by ordinary attachment access.
                with core.store._lock:
                    core.store.conn.execute("UPDATE ui26_attachment_uploads SET status='cancelled' WHERE session_id=? AND request_key='upload1'",(sid,))
                self.assertGreaterEqual(request('/api/features/attachments/original?session_id='+sid+'&request_key=upload1')[0],400)
                # Reopen the same durable Core and native stores; no prior
                # process-local source or approvals survive this boundary.
                material_mount.close(); enterprise.close(); http.shutdown(); http.server_close(); thread.join(); native.close(); core.stop()
                enterprise=CurrentEnterprise(root,'owner','default',account)
                core=CoreServer(root/'core.db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',material_turn_verifier=enterprise.material_turn_verifier)
                enterprise.bind_core(core); core.start(); native=SessionDB(root/'native.db')
                core.services.material_staging_dir=str(root/'stage')
                kernel=SimpleNamespace(runner=SimpleNamespace(_session_db=native))
                options=enterprise.application_options(kernel,None,lambda:live_identity[0])
                app=create_application(core.services,root=ui,identity_for=lambda s:dict(authenticated=True,principal='owner',profile='default') if s=='live-owner' else None,
                    verify_session=lambda r:'live-owner' if r.headers.get('Cookie')=='ui26_session=local-test-password' else None,
                    native_for=lambda _:None,selectors={('owner','default'):'live-owner'},
                    profile_config=dict(scopes={('owner','default'):profile}),
                    materials=dict(registry_root=root/'materials',allowed_mimes=['application/pdf']),**options)
                enterprise.bind_application(app)
                finance_port=app.services['enterprise.finance_import_port']
                raw_materials=app.services['attachments']
                material_mount=mount_c1_materials(app,ownership=enterprise.ownership,materials=raw_materials)
                self.assertIs(finance_port.materials,app.services['attachments'])
                svc=app.services['mimi_profiles'].services[('owner','default')]
                http=create_server(app,0);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
                self.assertGreaterEqual(request('/api/features/attachments/original?session_id='+sid+'&request_key=upload1')[0],400)
                from unittest.mock import patch
                from dataclasses import replace
                from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
                opened=[]; real_open=os.open; digest=uploaded['material_ref']['sha256']
                def observe_open(path,flags,*args,**kwargs):
                    name=os.path.basename(os.fsdecode(path))
                    if (name==digest or name.startswith('original-')) and flags & os.O_ACCMODE == os.O_RDONLY:
                        opened.append(name)
                    return real_open(path,flags,*args,**kwargs)
                with patch('os.open',side_effect=observe_open):
                    self.assertEqual(request(base+'/activate',{'session_id':sid,'event_id':str(mid)})[0],200)
                    # Deny each coarse action before asking to recover. Neither
                    # denial may mutate the current policy or open PDF bytes.
                    full=enterprise._authority.current()
                    for operation in ('import_prepare','import_status'):
                        restricted=AuthoritySnapshot(full.principal,full.active,tuple(g for g in full.grants if not (
                            g.object_kind=='enterprise_finance' and g.object_id==operation and g.action=='execute')))
                        enterprise._authority.replace(restricted)
                        before=enterprise._authority.current()
                        denied,_=request(fbase+('/prepare' if operation=='import_prepare' else '/status'),
                            dict(upload_key='upload1',request_key='import1',pages=[1]))
                        self.assertGreaterEqual(denied,400)
                        self.assertEqual(before,enterprise._authority.current())
                        self.assertEqual([],opened)
                        enterprise._authority.replace(full)
                    before=enterprise._authority.current()
                    code,rebound=request(fbase+'/status',dict(upload_key='upload1',request_key='import1',pages=[1]))
                    self.assertEqual(code,200,rebound); new_rid=rebound['payload']['request_id']
                    self.assertEqual(before,enterprise._authority.current(), 'status must not create document grants')
                    self.assertEqual(rebound['payload']['state'],'UNKNOWN')
                    self.assertEqual([],opened,'metadata preflight must not open original bytes')
                    code,recovered=request(fbase+'/approve_read',dict(request_id=new_rid))
                    self.assertEqual(code,200,('approve_read',recovered))
                    self.assertGreater(len(opened),0,'approved read should verify the actual bytes')
                    for operation in ('approve_processing','status'):
                        code,recovered=request(fbase+'/'+operation,dict(request_id=new_rid))
                        self.assertEqual(code,200,(operation,recovered))
                self.assertEqual(recovered['payload']['state'],'COMPLETE')
                self.assertEqual(recovered['payload']['revision'],result['payload']['revision'])
                from adapters.multimodal.ui26_materials import accepted_finance_source
                from adapters.capability_contracts import MaterialRef
                from deploy.mimi_cli.finance_first_import import _read_original
                scope=('owner','default',sid)
                with finance_port.effect_context(enterprise._native['selector'],request_id=new_rid) as context:
                    row,registry,raw=accepted_finance_source(finance_port.materials,scope,'upload1',account,request_key='import1',pages=[1])
                    self.assertEqual(context.material_ref,uploaded['material_ref'])
                    self.assertEqual(raw,buffer.getvalue())
                    self.assertEqual(_read_original(app.services['enterprise'],registry,MaterialRef.from_dict(context.material_ref)),buffer.getvalue())
                self.assertEqual(1,core.store.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0])
                self.assertEqual(1,core.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0])
                for bad_scope,bad_account,bad_request,bad_pages in [(scope,'wrong','import1',[1]),(scope,account,'wrong',[1]),(scope,account,'import1',[2]),(('owner','default','wrong'),account,'import1',[1])]:
                    with self.assertRaises((PermissionError,ValueError)):
                        accepted_finance_source(finance_port.materials,bad_scope,'upload1',bad_account,request_key=bad_request,pages=bad_pages)
                doc_path=registry.resolve(MaterialRef.from_dict(context.material_ref)); saved=doc_path.read_bytes()
                try:
                    doc_path.write_bytes(saved[:-1]+bytes([saved[-1]^1]))
                    with self.assertRaises(PermissionError):
                        accepted_finance_source(finance_port.materials,scope,'upload1',account,request_key='import1',pages=[1])
                finally: doc_path.write_bytes(saved)
                blob_path=Path(core.store.blob_dir)/context.material_ref['sha256']; blob_saved=blob_path.read_bytes()
                try:
                    blob_path.write_bytes(blob_saved[:-1]+bytes([blob_saved[-1]^1]))
                    with self.assertRaises(PermissionError):
                        accepted_finance_source(finance_port.materials,scope,'upload1',account,request_key='import1',pages=[1])
                finally: blob_path.write_bytes(blob_saved)
                self.assertGreaterEqual(request('/api/features/attachments/original?session_id='+sid+'&request_key=upload1')[0],400)
                # Denial must also precede source revalidation after a prior
                # approved read has installed an active source reference.
                full=enterprise._authority.current()
                for operation in ('import_prepare','import_status'):
                    restricted=AuthoritySnapshot(full.principal,full.active,tuple(g for g in full.grants if not (
                        g.object_kind=='enterprise_finance' and g.object_id==operation and g.action=='execute')))
                    enterprise._authority.replace(restricted); before=enterprise._authority.current(); opened.clear()
                    with patch('os.open',side_effect=observe_open):
                        denied,_=request(fbase+('/prepare' if operation=='import_prepare' else '/status'),
                            dict(upload_key='upload1',request_key='import1',pages=[1]))
                    self.assertGreaterEqual(denied,400); self.assertEqual(before,enterprise._authority.current()); self.assertEqual([],opened)
                    enterprise._authority.replace(full)
                if revoked_action:
                    current=enterprise._authority.current()
                    document=recovered['payload']['document_id']
                    selected=[g for g in current.grants if g.object_kind=='financial_document' and
                              g.object_id==document and g.action==revoked_action]
                    self.assertEqual(1,len(selected))
                    revoked=AuthoritySnapshot(current.principal,current.active,tuple(
                        replace(g,revoked=True) if g in selected else g for g in current.grants))
                    enterprise._authority.replace(revoked)
                    before=enterprise._authority.current(); opened.clear()
                    with patch('os.open',side_effect=observe_open):
                        denied,_=request(fbase+'/status',dict(upload_key='upload1',request_key='import1',pages=[1]))
                    self.assertGreaterEqual(denied,400)
                    self.assertEqual(before,enterprise._authority.current())
                    self.assertEqual([],opened)
                    # Removing the revoked entry must not erase its durable
                    # tombstone or permit admission to recreate the grant.
                    missing=AuthoritySnapshot(before.principal,before.active,tuple(g for g in before.grants if not (
                        g.object_kind=='financial_document' and g.object_id==document and g.action==revoked_action)))
                    enterprise._authority.replace(missing); opened.clear()
                    with patch('os.open',side_effect=observe_open):
                        denied,_=request(fbase+'/status',dict(upload_key='upload1',request_key='import1',pages=[1]))
                    self.assertGreaterEqual(denied,400)
                    self.assertEqual(missing,enterprise._authority.current()); self.assertEqual([],opened)
                    with self.assertRaises(PermissionError): enterprise._authority.replace(current)
                    self.assertEqual(missing,enterprise._authority.current())
                    from deploy.mimi_cli.mimi_enterprise_finance import _revocation_event
                    tombstone='hermes:'+_revocation_event(enterprise,document,revoked_action)
                    self.assertIsNotNone(core.store.conn.execute("SELECT 1 FROM source_events WHERE idempotency_key=? AND kind='finance_document_revoked'",(tombstone,)).fetchone())
                    return
                # Revoke the real processing ticket using a signed native /stop
                # event after the actual UI approval, then check status denies.
                stop_id=native.append_message(sid,'user','/stop')
                processing=finance_port._requests[new_rid]['processing']
                revoke_payload=dict(ticket=processing['ticket'],binding=processing['binding'])
                stop_event=dict(sender='owner',chat=sid,profile='default',event_id=str(stop_id),text='/stop')
                signer=enterprise.material_turn_verifier.signer(sid)
                packet=dict(payload=revoke_payload,credential=signer.issue(stop_event,'processing_revoke',revoke_payload))
                self.assertEqual({'revoked':True},core.services.material_authority.call('processing_revoke',packet,None))
                self.assertGreaterEqual(request(fbase+'/status',dict(request_id=new_rid))[0],400)
                read_binding=finance_port._requests[new_rid]['read']['binding']
                stop_id=native.append_message(sid,'user','/stop')
                read_payload=dict(binding=read_binding)
                read_event=dict(sender='owner',chat=sid,profile='default',event_id=str(stop_id),text='/stop')
                read_packet=dict(payload=read_payload,credential=signer.issue(read_event,'material_revoke',read_payload))
                self.assertTrue(core.services.material_authority.call('revoke',read_packet,None)['revoked'])
                self.assertGreaterEqual(request(fbase+'/status',dict(request_id=new_rid))[0],400)
                # Closing the actual held source is a revoke, not a new grant.
                enterprise._session.close()
                self.assertGreaterEqual(request(fbase+'/status',dict(request_id=new_rid))[0],400)
                self.assertGreaterEqual(request('/api/features/attachments/original?session_id=wrong&request_key=upload1')[0],400)
                svc.revoke(port,route['route_id'],route['revision'])
                self.assertGreaterEqual(request('/api/features/attachments/original?session_id='+sid+'&request_key=upload1')[0],400)
            finally:
                material_mount.close(); self.assertIs(finance_port.materials,raw_materials); self.assertIs(app.services['attachments'],raw_materials); enterprise.close();http.shutdown();http.server_close();thread.join();native.close();core.stop()
            from assisthub_core.store import Store
            reopened=Store(root/'core.db',root/'blobs')
            try:
                self.assertEqual('cancelled',reopened.conn.execute(
                    "SELECT status FROM ui26_attachment_uploads WHERE session_id=? AND request_key='upload1'",(sid,)).fetchone()[0])
                self.assertEqual(1,reopened.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0])
                self.assertEqual(buffer.getvalue(),(Path(reopened.blob_dir)/uploaded['material_ref']['sha256']).read_bytes())
            finally: reopened.close()
