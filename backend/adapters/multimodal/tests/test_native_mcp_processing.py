"""Native processing proof over real held Broker/Core; synthetic native events."""
import importlib.util
from pathlib import Path
import time
import unittest

from adapters.secretary_school.tests.test_d03_extraction_assembly import ExtractionPreparationTests
from core.tests.test_material_authority import event, material


def _ib62_core(root, pipe):
    from assisthub_core.server import CoreServer
    from adapters.secretary_school.turn_auth import TurnVerifier
    core=CoreServer(Path(root)/'db',Path(root)/'blobs',Path(root)/'w',host_socket_path=Path(root)/'h',
        material_turn_verifier=TurnVerifier(b'k'*32,owner='owner',chat='chat'),
        extraction_registry_socket=str(Path(root)/'b'))
    bindings=core.install_native_enterprise_bindings()
    assert bindings.fence is core.notification_fence is core.store.notification_fence
    core.start()
    try:pipe.send(__import__('os').getpid());pipe.recv()
    finally:core.stop();pipe.close()


def _ib62_broker(root, pipe):
    import os
    from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
    from adapters.secretary_school.runtime import SchoolBroker
    from adapters.secretary_school.broker import BrokerServer
    verifier=TurnVerifier(b'k'*32,owner='owner',chat='chat')
    signer=TurnSigner(b'k'*32,owner='owner',chat='chat')
    broker=SchoolBroker(None,verifier,provider_env={},spool_dir=root,
        material_host_socket=Path(root)/'h',native_signer=signer)
    server=BrokerServer(Path(root)/'b',broker,school_uid=os.geteuid());server.start()
    try:pipe.send(os.getpid());pipe.recv()
    finally:server.stop();pipe.close()


class NativeProcessingProducerTests(ExtractionPreparationTests):
    def test_native_processing_reply_dispatches_without_exposing_proof(self):
        import asyncio, json, socket, sys
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch
        from adapters.multimodal.production import MMJobStore
        data,control=(self.root/'media').resolve(),(self.root/'control').resolve()
        data.mkdir(mode=0o700); control.mkdir(mode=0o700)
        jobs=MMJobStore(data,control_root=control);jobs.guard.initialize_live()
        repo=Path(__file__).resolve().parents[3]
        spec=importlib.util.spec_from_file_location('test_native_asr_dispatch',repo/'deploy/hermes/plugins/school_ingress/__init__.py')
        module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module
        self.addCleanup(sys.modules.pop,spec.name,None);spec.loader.exec_module(module)
        spec2=importlib.util.spec_from_file_location('test_dispatch_manager',
            '/Users/run176504/.control-plane/refs/hermes-agent-hk-20261017/tools/slash_confirm.py')
        manager=importlib.util.module_from_spec(spec2);spec2.loader.exec_module(manager)
        tools=ModuleType('tools');tools.slash_confirm=manager
        identity=ModuleType('gateway.session_identity')
        identity.identity_of=lambda source:SimpleNamespace(runtime_profile='school',transport_profile='school')
        gateway=ModuleType('gateway');gateway.__path__=[]
        source=SimpleNamespace(user_id='owner',chat_id='chat',profile='school',message_id='approval',
                               platform=SimpleNamespace(value='lark'))
        native=('owner','chat','school','school','lark');host=socket.gethostname()
        lease=module.NativeMaterialLease(('owner','chat','secretary-school','request-1'),self.source)
        lease.native_binding=native;lease.native_host=host;lease.native_lifecycle=lambda:True
        module._material_tasks[lease.key]=lease
        key='school-selection:'+json.dumps(native,separators=(',',':'))
        self.addCleanup(module._events.clear)
        calls=[]
        def consumer(proof,args):
            calls.append((proof,args))
            return {'status':'unavailable','coverage_gaps':['synthetic_consumer']}
        with patch.dict(sys.modules,{'tools':tools,'gateway':gateway,'gateway.session_identity':identity}), \
             patch.object(module,'binding',return_value={'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat'}), \
             patch.object(module,'_native_platform_allowed',return_value=True), \
             patch.object(module,'_material_projection',return_value=dict(owner='owner',chat='chat',blob_root=str(data),
                 mm_control_root=str(control),host_ref='synthetic-native-host',material_authority_required=True)), \
             patch.object(module,'_current_event',return_value=dict(event(),materials=[material()])), \
             patch.object(module,'_native_asr_stdio',side_effect=consumer):
            initial=module.pre_tool_call('mcp__multimodal__transcribe_audio',dict(material_ref=material(),options={}))
            self.assertIn('school process',initial['message'])
            pending=lease.pending
            text='school process '+pending.approval['nonce']+' dispatch,resume,release'
            raw=SimpleNamespace(source=source,message_id='approval',text=text,internal=False,allow_gateway_control=True)
            snapshot=dict(source=source,event_id='approval',text=text,paths=(),internal=False,control=True)
            who=event('approval',text);module._events[module._event_key(who)]=(time.time()+60,who)
            wrong_text='school process wrong-nonce dispatch,release'
            wrong_source=SimpleNamespace(user_id='owner',chat_id='chat',profile='school',message_id='wrong',
                                         platform=SimpleNamespace(value='lark'))
            wrong=SimpleNamespace(source=wrong_source,message_id='wrong',text=wrong_text,internal=False,allow_gateway_control=True)
            wrong_snapshot=dict(source=wrong_source,event_id='wrong',text=wrong_text,paths=(),internal=False,control=True)
            self.assertIn('refused',asyncio.run(module.native_selection_dispatch(wrong,wrong_snapshot,native_lifecycle=lambda:True)))
            self.assertIsNotNone(manager.get_pending(key))
            result=asyncio.run(module.native_selection_dispatch(raw,snapshot,native_lifecycle=lambda:True))
        self.assertIn('synthetic_consumer',result)
        self.assertEqual(len(calls),1)
        self.assertNotIn(calls[0][0]['handle'],result)
        self.assertIsNone(self.source.connection)

    def test_tool_hook_registers_approval_before_processing(self):
        import sys
        from types import ModuleType
        from unittest.mock import patch
        from adapters.multimodal.production import MMJobStore
        data,control=(self.root/'media').resolve(),(self.root/'control').resolve()
        data.mkdir(mode=0o700); control.mkdir(mode=0o700)
        MMJobStore(data,control_root=control).guard.initialize_live()
        repo=Path(__file__).resolve().parents[3]
        spec=importlib.util.spec_from_file_location('test_native_asr_hook',repo/'deploy/hermes/plugins/school_ingress/__init__.py')
        module=importlib.util.module_from_spec(spec); sys.modules[spec.name]=module
        self.addCleanup(sys.modules.pop,spec.name,None); spec.loader.exec_module(module)
        manager_spec=importlib.util.spec_from_file_location('test_slash_confirm',
            '/Users/run176504/.control-plane/refs/hermes-agent-hk-20261017/tools/slash_confirm.py')
        manager=importlib.util.module_from_spec(manager_spec);manager_spec.loader.exec_module(manager)
        tools=ModuleType('tools');tools.slash_confirm=manager
        who=event();who['materials']=[material()]
        lease=module.NativeMaterialLease(module._event_key(who),self.source)
        lease.native_binding=('owner','chat','school','school','lark')
        lease.native_host='host'; lease.native_lifecycle=lambda:True
        module._material_tasks[lease.key]=lease
        projection=dict(owner='owner',chat='chat',blob_root=str(data),mm_control_root=str(control),
                        host_ref='synthetic-native-host',material_authority_required=True)
        with patch.dict(sys.modules,{'tools':tools}), patch.object(module,'_current_event',return_value=who), \
                patch.object(module,'_material_projection',return_value=projection):
            result=module.pre_tool_call('mcp__multimodal__transcribe_audio',dict(material_ref=material(),options={}))
            self.assertEqual(result['action'],'block')
            self.assertIn('school process',result['message'])
            self.assertIsInstance(lease.pending,module.NativeASRProcessingPending)
            self.assertIs(manager.get_pending(lease.pending.key)['handler'],lease.pending)
            manager.clear(lease.pending.key)
            self.assertIsNone(self.source.connection)

    def test_distinct_native_approval_issues_held_processing_proof(self):
        from adapters.multimodal.production import MMJobStore
        data, control = (self.root/'media').resolve(), (self.root/'control').resolve()
        data.mkdir(mode=0o700); control.mkdir(mode=0o700)
        jobs = MMJobStore(data, control_root=control)
        jobs.guard.initialize_live()
        path = Path(__file__).resolve().parents[3]/'deploy/hermes/plugins/school_ingress/__init__.py'
        spec = importlib.util.spec_from_file_location('test_native_asr_ingress',path)
        module = importlib.util.module_from_spec(spec)
        import sys
        sys.modules[spec.name]=module; self.addCleanup(sys.modules.pop,spec.name,None)
        spec.loader.exec_module(module)
        native_binding=('owner','chat','school','school','lark')
        lease=module.NativeMaterialLease(('owner','chat','secretary-school','request-1'),self.source)
        source_event=event()
        pending=module.NativeASRProcessingPending('test',lease,source_event,
            material(),{},jobs,'synthetic-native-host',native_binding,'synthetic-host',lambda:True)
        with self.assertRaises(PermissionError): pending.issue('native-processing')
        who=event('approved-event','school process '+pending.approval['nonce']+' dispatch,resume,release')
        module._events[module._event_key(who)]=(time.time()+60,dict(who))
        self.addCleanup(module._events.clear)
        capture=(object(),{'paths':()},native_binding,'synthetic-host',who)
        for altered in (
            (object(), {'paths':('unexpected',)}, native_binding, 'synthetic-host', who),
            (object(), {'paths':()}, native_binding, 'other-host', who),
            (object(), {'paths':()}, native_binding, 'synthetic-host', dict(who,event_id=source_event['event_id'])),
            (object(), {'paths':()}, native_binding, 'synthetic-host', dict(who,text='yes')),
            (object(), {'paths':()}, native_binding, 'synthetic-host', dict(who,sender='other')),
        ):
            token=module._native_selection_capture.set(altered)
            try:
                with self.assertRaises(PermissionError): pending.issue('native-processing')
            finally:
                module._native_selection_capture.reset(token)
        token=module._native_selection_capture.set(capture)
        try:
            proof=pending.issue('native-processing')
        finally:
            module._native_selection_capture.reset(token)
        self.assertEqual(proof['preparation']['material'],material())
        self.assertEqual(proof['processing_envelope']['payload']['consent']['event_id'],'approved-event')
        self.assertEqual(proof['preparation']['processing_binding']['principal']['task'],self.source.binding['task'])
        args=dict(material_ref=material(),options={})
        result=self.client.call_sync('native_extraction_admit',dict(proof,arguments=args),{})
        self.assertEqual(result,{'status':'ok','data':{'allowed':True}})
        token=module._native_selection_capture.set(capture)
        try:
            with self.assertRaises(PermissionError): pending.issue('native-processing')
        finally:
            module._native_selection_capture.reset(token)
        self.source.close()
        with self.assertRaises(ValueError):
            self.client.call_sync('native_extraction_admit',dict(proof,arguments=args),{})


if __name__=='__main__': unittest.main()


class ActualGatewayConsumerTests(unittest.TestCase):
    def test_real_mm_kill_after_fake_post_requires_original_attempt_reconciliation(self):
        self._exercise('crash')

    def test_recovery_expiry_denies_original_attempt(self):
        self._exercise('crash-expiry')

    def test_recovery_stop_denies_original_attempt(self):
        self._exercise('crash-stop')

    def test_recovery_source_eof_denies_original_attempt(self):
        self._exercise('crash-eof')

    def test_native_event_to_actual_stdio_wav_and_core_lineage(self):
        self._exercise('positive')

    def test_native_pending_expiry_blocks_consumer(self):
        self._exercise('expiry')

    def test_native_pending_stop_blocks_consumer(self):
        self._exercise('stop')

    def test_native_pending_source_eof_blocks_consumer(self):
        self._exercise('eof')

    def _exercise(self, scenario):
        import asyncio, ast, json, multiprocessing, os, shutil, sqlite3, subprocess, sys, tempfile
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch
        from adapters.multimodal.production import MMJobStore, MaterialRegistry
        from adapters.secretary_school.runtime import SchoolBroker
        from adapters.secretary_school.turn_auth import TurnVerifier
        from assisthub_core.server import CoreServer
        repo=Path(__file__).resolve().parents[3]
        base=(repo/'work/d03/I-B/epoch4/native-fixture').resolve()
        separate=tempfile.TemporaryDirectory(prefix='ib62-',dir='/private/tmp');self.addCleanup(separate.cleanup)
        service_root=Path(separate.name).resolve();mp=multiprocessing.get_context('spawn');children=[]
        def launch(target):
            parent,child=mp.Pipe();process=mp.Process(target=target,args=(str(service_root),child));process.start();child.close()
            children.append((process,parent));self.assertTrue(parent.poll(10),'service start timeout');return parent.recv()
        def stop_children():
            for process,parent in reversed(children):
                if process.is_alive():parent.send('stop')
                process.join(10)
                if process.is_alive():process.terminate();process.join()
                parent.close()
        self.addCleanup(stop_children)
        core_pid=launch(_ib62_core);broker_pid=launch(_ib62_broker)
        self.assertEqual(len({os.getpid(),core_pid,broker_pid}),3)
        pin=(repo/'work/d03/I-B/epoch5/native-pin').resolve(); host=base/'host-test-student'
        (host/'plugins/school_ingress/tests').mkdir(parents=True,exist_ok=True)
        for name in ('patch_hermes_student_identity.py','patch_hermes_school_stop.py','patch_hermes_material_authority.py'):
            shutil.copyfile(repo/'deploy/hermes'/name,host/name)
        shutil.copyfile(repo/'deploy/hermes/plugins/school_ingress/__init__.py',host/'plugins/school_ingress/__init__.py')
        path=repo/'deploy/hermes/test_patch_hermes_student_identity.py'
        spec=importlib.util.spec_from_file_location('ib62_native_support',path)
        support=importlib.util.module_from_spec(spec);sys.modules[spec.name]=support
        self.addCleanup(sys.modules.pop,spec.name,None);spec.loader.exec_module(support)
        support.HERE=host;support.PIN=pin;support.STATE=Path('/private/tmp')
        f=support.StudentNativeIdentityTests(methodName='runTest');self.addCleanup(f.doCleanups)
        def core(*args,**kw):
            kw['material_turn_verifier']=TurnVerifier(b'k'*32,owner='owner',chat='chat')
            kw['extraction_registry_socket']=str(Path(kw['host_socket_path']).parent/'s.sock')
            return CoreServer(*args,**kw)
        with patch.object(f,'prepare_pin',return_value=None),patch('assisthub_core.server.CoreServer',core):
            f.setUp()
        patcher=support.load(repo/'deploy/hermes/patch_hermes_material_authority.py','ib62_material_patcher')
        patcher.install(f.native_root);patcher.install(f.native_root,check=True)
        source_path=f.native_root/'gateway/run_inbound.py'; source_code=source_path.read_text()
        cls=next(n for n in ast.parse(source_code).body if isinstance(n,ast.ClassDef) and n.name=='GatewayInboundMixin')
        nodes=[n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and
            (n.name=='_handle_message' or n.name.startswith(('_hm_material','_hm_native_selection','_hm_student','_student_','_run_student')))]
        namespace=dict(f.runner._handle_message.__func__.__globals__)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module='__future__',
            names=[ast.alias(name='annotations')],level=0)]+nodes,type_ignores=[])),str(source_path),'exec'),namespace)
        for node in nodes:setattr(type(f.runner),node.name,namespace[node.name])
        f.runner._run_post_turn_hooks=lambda **kwargs:asyncio.sleep(0)
        slash=support.load(Path('/Users/run176504/.control-plane/refs/hermes-agent-hk-20261017/tools/slash_confirm.py'),'tools.slash_confirm')
        sys.modules['tools'].slash_confirm=slash
        data,control=(f.root/'media').resolve(),(f.root/'control').resolve()
        data.mkdir(mode=0o700);control.mkdir(mode=0o700)
        jobs=MMJobStore(data,control_root=control);jobs.guard.initialize_live()
        registry=MaterialRegistry(data,'owner',canonical_reads=True,recovery_guard=jobs.guard)
        config=dict(owner='owner',chat='chat',profile_ref='secretary-school',host_ref='synthetic-native-host',
            blob_root=str(data),mm_control_root=str(control),free_quota_only_confirmed=False,
            material_authority_required=True,material_authority_broker=str(service_root/'b'),
            processing_authority_broker=str(service_root/'b'))
        host_config=f.root/'mm.json';host_config.write_text(json.dumps(config));host_config.chmod(0o640)
        fake_dir=base/'fake-provider';fake_dir.mkdir(exist_ok=True)
        (fake_dir/'ib62_fake_provider.py').write_text(FAKE_HOST_BOOTSTRAP)
        local_env=dict(ASSISTHUB_MULTIMODAL_HOST=str(host_config.resolve()),
            ASSISTHUB_CAPABILITY_HOST_FACTORY='ib62_fake_provider:load',
            PYTHONPATH=str(fake_dir)+os.pathsep+str(repo/'core')+os.pathsep+str(repo),
            PATH=os.environ['PATH'],PYTHONDONTWRITEBYTECODE='1',IB62_TRACE=str(f.root/'fake-post.jsonl'),
            IB62_STARTS=str(f.root/'mm-starts.jsonl'))
        if scenario.startswith('crash'):local_env['IB62_HOLD']='1'
        config_module=ModuleType('hermes_cli.config')
        config_module.load_config_readonly=lambda:dict(mcp_servers={'multimodal':{'env':local_env}})
        media=f.root/'native.mp4'
        subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
            'sine=frequency=440:duration=0.25','-c:a','aac',str(media)],check=True,timeout=30)
        requested_options={}
        async def agent(event,*unused):
            tokens=f.runner._set_session_env(SimpleNamespace(source=event.source,session_key='session:chat'))
            try:
                ref=f.plugin._current_event()['materials'][0]
                result=f.plugin.pre_tool_call('mcp__multimodal__transcribe_audio',dict(material_ref=ref,options=dict(requested_options)))
                self.assertEqual(result['action'],'block',result)
                return result['message']
            finally:f.runner._clear_session_env(tokens)
        f.runner._handle_message_with_agent=agent
        with patch.dict(sys.modules,{'hermes_cli.config':config_module}), \
                patch.object(f.plugin,'binding',return_value=dict(SCHOOL_OWNER_ID='owner',SCHOOL_CHAT_ID='chat',
                    SCHOOL_BROKER_SOCKET=str(service_root/'b'))), \
                patch.object(f.plugin,'_material_registry',return_value=registry), \
                patch.object(f.plugin,'_multimodal_outbound_active',return_value=False):
            initial=asyncio.run(f.runner._handle_message(f.event('native-a','Please transcribe',
                media_urls=[str(media)],media_types=['video'])))
            pending=next(iter(slash._pending.values()))
            self.assertIn('school process',initial)
            self.assertIsNotNone(pending['handler'].lease.source.connection)
            text='school process '+pending['confirm_id']+' dispatch,resume,release'
            if scenario == 'positive':
                rejected=asyncio.run(f.runner._handle_message(f.event('native-wrong','school process wrong-nonce dispatch,resume,release')))
                self.assertIn('refused',rejected)
                self.assertIsNotNone(slash.get_pending(pending['handler'].key))
                self.assertFalse((f.root/'fake-post.jsonl').exists())
            if scenario == 'expiry':
                pending['handler'].approval['expires']=int(time.time())-1
                self.assertTrue(pending['handler'].ended.wait(3), 'pending expiry did not close')
            elif scenario == 'stop':
                self.assertEqual(asyncio.run(f.runner._handle_message(f.event('native-stop','/stop'))),'native-stop')
                self.assertTrue(pending['handler'].ended.wait(3), 'stop did not close pending')
            elif scenario == 'eof':
                process,parent=children[-1]
                parent.send('stop');process.join(5)
                self.assertEqual(process.exitcode,0)
                self.assertTrue(pending['handler'].ended.wait(3), 'broker EOF did not close pending')
            if scenario.startswith('crash'):
                async def kill_after_post():
                    import signal
                    task=asyncio.create_task(f.runner._handle_message(f.event('native-b',text)))
                    marker=f.root/'fake-post.jsonl'
                    for _ in range(500):
                        if marker.exists() and marker.stat().st_size:break
                        if task.done():self.fail('MM returned before fake POST: '+str(task.result()))
                        await asyncio.sleep(.02)
                    else:self.fail('fake POST did not begin')
                    record=json.loads(marker.read_text().splitlines()[0])
                    self.assertEqual(record['method'],'POST')
                    self.assertNotIn(record['pid'],(os.getpid(),core_pid,broker_pid))
                    os.kill(record['pid'],signal.SIGKILL)
                    return await asyncio.wait_for(task,10)
                result=asyncio.run(kill_after_post())
                unknown=json.loads(result)
                self.assertEqual(unknown['status'],'unknown')
                rows=json.loads((data/'jobs.json').read_text())
                self.assertEqual(len(rows),1)
                attempt,(job,meta)=next(iter(rows.items()))
                self.assertEqual(meta['phase'],'submitting')
                self.assertEqual(job['attempt_id'],attempt)
                self.assertEqual(unknown['job_ref'],attempt)
                self.assertEqual(len((f.root/'fake-post.jsonl').read_text().splitlines()),1)
                from copy import deepcopy
                from adapters.capability_contracts import MaterialRef, ProviderJob
                from adapters.multimodal.asr import validate_unknown_recovery
                prior=meta['processing_binding']['principal']
                recovery_identity=dict(owner_ref=prior['owner'],chat_id=prior['chat'],
                    profile_ref=prior['profile'],host_ref=prior['host'])
                original_ref=MaterialRef.from_dict(meta['source_material_ref'])
                bad_meta=deepcopy(meta);bad_meta['processing_binding']['arguments_sha256']='0'*64
                bad_meta['derived_relation']['processing_binding']['arguments_sha256']='0'*64
                with self.assertRaises(PermissionError):
                    validate_unknown_recovery((ProviderJob.from_dict(job),bad_meta),original_ref,
                        recovery_identity,{'job_ref':attempt})
                evidence=base/('crash-65-'+attempt.replace(':','-'));evidence.mkdir()
                (evidence/'fake-post.jsonl').write_text((f.root/'fake-post.jsonl').read_text())
                (evidence/'journal.json').write_text(json.dumps(dict(attempt=attempt,job=job,metadata=meta,
                    source_open=pending['handler'].lease.source.connection is not None),sort_keys=True,indent=2)+'\n')
                self.assertIsNone(pending['handler'].lease.source.connection)
                requested_options['job_ref']=attempt
                outsider=f.event('native-wrong-owner','Reconcile this attempt',user_id='other',
                    media_urls=[str(media)],media_types=['video'])
                asyncio.run(f.runner._handle_message(outsider))
                self.assertFalse(slash._pending)
                self.assertEqual(len((f.root/'fake-post.jsonl').read_text().splitlines()),1)
                if scenario == 'crash':
                    other_media=f.root/'different.mp4'
                    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
                        'sine=frequency=880:duration=0.25','-c:a','aac',str(other_media)],check=True,timeout=30)
                    wrong_prompt=asyncio.run(f.runner._handle_message(f.event('native-wrong-material','Reconcile',
                        media_urls=[str(other_media)],media_types=['video'])))
                    self.assertIn('school process',wrong_prompt)
                    wrong=next(iter(slash._pending.values()))
                    wrong_reply='school process '+wrong['confirm_id']+' resume,release'
                    denied=json.loads(asyncio.run(f.runner._handle_message(f.event('native-wrong-approve',wrong_reply))))
                    self.assertEqual(denied['capability_outcome'],'needs_authorization',denied)
                    self.assertEqual(len((f.root/'fake-post.jsonl').read_text().splitlines()),1)
                prompt=asyncio.run(f.runner._handle_message(f.event('native-recover-source','Reconcile this attempt',
                    media_urls=[str(media)],media_types=['video'])))
                self.assertIn('school process',prompt)
                resume=next(iter(slash._pending.values()))
                self.assertNotEqual(resume['handler'].lease.source.binding['task'],job['task_ref'])
                self.assertEqual(resume['handler'].approval['binding']['attempt_id'],attempt)
                reply='school process '+resume['confirm_id']+' resume,release'
                if scenario == 'crash-expiry':
                    resume['handler'].approval['expires']=int(time.time())-1
                    self.assertTrue(resume['handler'].ended.wait(3))
                elif scenario == 'crash-stop':
                    self.assertEqual(asyncio.run(f.runner._handle_message(f.event('native-recover-stop','/stop'))),'native-stop')
                    self.assertTrue(resume['handler'].ended.wait(3))
                elif scenario == 'crash-eof':
                    process,parent=children[-1];parent.send('stop');process.join(5)
                    self.assertEqual(process.exitcode,0)
                    self.assertTrue(resume['handler'].ended.wait(3))
                recovered=asyncio.run(f.runner._handle_message(f.event('native-recover-approve',reply)))
                if scenario != 'crash':
                    self.assertIn('refused',recovered)
                    self.assertEqual(len((f.root/'fake-post.jsonl').read_text().splitlines()),1)
                    return
                recovered=json.loads(recovered)
                self.assertEqual(recovered['capability_outcome'],'unknown',recovered)
                capability=(recovered.get('data') or {}).get('capability_result') or (recovered.get('error') or {}).get('capability_result')
                self.assertIsNotNone(capability,recovered)
                self.assertEqual(capability['job_ref'],attempt)
                self.assertEqual(len((f.root/'fake-post.jsonl').read_text().splitlines()),1)
                starts=[json.loads(line)['pid'] for line in (f.root/'mm-starts.jsonl').read_text().splitlines()]
                self.assertEqual(len(starts),3)  # killed, wrong material, valid current source
                self.assertEqual(len(set(starts)),3)
                after=json.loads((data/'jobs.json').read_text())
                self.assertEqual(after[attempt][0]['state'],'unknown')
                self.assertEqual(after[attempt][1]['phase'],'submitting')
                (evidence/'reconciliation.json').write_text(json.dumps(dict(
                    attempt=attempt, outcome=recovered['capability_outcome'],
                    durable_state=after[attempt][0]['state'], durable_phase=after[attempt][1]['phase'],
                    mm_process_ids=starts, fake_post_count=len((f.root/'fake-post.jsonl').read_text().splitlines()),
                    fresh_source_event='native-recover-source', independent_approval_event='native-recover-approve',
                    fixture='synthetic gateway identity, local httpx.MockTransport'),sort_keys=True,indent=2)+'\n')
                return
            result=asyncio.run(f.runner._handle_message(f.event('native-b',text)))
            if scenario != 'positive':
                self.assertIn('refused',result)
                self.assertFalse((f.root/'fake-post.jsonl').exists())
                return
        value=json.loads(result)
        with sqlite3.connect(service_root/'db') as db:
            before_rows=db.execute('SELECT relation FROM derived_materials').fetchall()
        job_file=data/'jobs.json'
        state=json.loads(job_file.read_text()) if job_file.exists() else {}
        self.assertEqual(value['capability_outcome'],'ok',dict(result=value,derived_rows=len(before_rows),jobs=state))
        self.assertEqual(value['data']['capability_result']['data']['transcript_clean'],'SYNTHETIC TRANSCRIPT')
        trace=[json.loads(line) for line in (f.root/'fake-post.jsonl').read_text().splitlines()]
        self.assertEqual([item['method'] for item in trace],['POST'])
        self.assertEqual(len({os.getpid(),core_pid,broker_pid,trace[0]['pid']}),4)
        with sqlite3.connect(service_root/'db') as db:
            rows=db.execute('SELECT relation FROM derived_materials').fetchall()
        self.assertEqual(len(rows),1)
        relation=json.loads(rows[0][0]);child=__import__('adapters.capability_contracts',fromlist=['MaterialRef']).MaterialRef.from_dict(relation['child'])
        import hashlib, wave
        content=registry.content(child);self.assertEqual(hashlib.sha256(content).hexdigest(),child.sha256)
        with wave.open(str(registry.resolve(child)),'rb') as wav:self.assertGreater(wav.getnframes(),0)
        evidence=base/('evidence-62-'+relation['attempt'].replace(':','-'));evidence.mkdir()
        (evidence/'synthetic-derived.wav').write_bytes(content)
        (evidence/'lineage.json').write_text(json.dumps(dict(relation=relation,
            sha256=hashlib.sha256(content).hexdigest(),bytes=len(content),
            process_ids=dict(gateway=os.getpid(),core=core_pid,broker=broker_pid,mm=trace[0]['pid']),
            fake_provider_requests=trace,fixture='synthetic native identity and local httpx.MockTransport'),
            ensure_ascii=False,sort_keys=True,indent=2)+'\n')


FAKE_HOST_BOOTSTRAP='''import json, os
from adapters.multimodal import production as p
from adapters.multimodal.providers.bailian import BailianBinding, BailianClient
from adapters.multimodal.tests.bailian_fakes import FakeHTTP, binding_values, secret_reader, reply
def load():
    with open(os.environ['IB62_STARTS'],'a') as stream:
        stream.write(json.dumps({'pid':os.getpid()})+'\\n')
    ctx=p.load_host_context()
    binding=BailianBinding(**binding_values(budget_ref=p.BUDGET_REF, data_policy=('video',)))
    fake=FakeHTTP(reply({'choices':[{'message':{'content':'SYNTHETIC TRANSCRIPT'}}], 'usage':{'audio_seconds':1}}))
    def record(request):
        with open(os.environ['IB62_TRACE'],'a') as stream:
            stream.write(json.dumps({'pid':os.getpid(),'method':request.method})+'\\n')
            stream.flush()
        if os.environ.get('IB62_HOLD')=='1':
            import threading
            threading.Event().wait(60)
    fake.before_send=record
    return {'binding':binding,'client':BailianClient(binding,fake.transport,secret_reader,ctx['usage_sink'])}
'''
