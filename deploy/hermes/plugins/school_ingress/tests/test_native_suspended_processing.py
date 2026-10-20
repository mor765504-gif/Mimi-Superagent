"""Actual pinned native reply lifecycle + held broker/Core + MM + receipt readback.

Only native signing INPUT and local documents are synthetic. No providers,
reference edits, model approvals, fake issuer/transport/receipt or live profiles.
"""
import asyncio
from copy import deepcopy
import io
import json
import threading
import time
import unittest
from unittest.mock import patch

from adapters.multimodal.production import MMJobStore, ProcessingBrokerAuthority
from adapters.secretary_school.broker import MaterialSourceClient
from assisthub_core.store import open_reader
from deploy.hermes.plugins.school_ingress.tests import test_native_selection_producer as selection_tests


class NativeSuspendedProcessingTests(unittest.TestCase):
    dispatch=selection_tests.NativeSelectionProducerTests.dispatch
    pending=selection_tests.NativeSelectionProducerTests.pending
    ask=selection_tests.NativeSelectionProducerTests.ask
    answer=selection_tests.NativeSelectionProducerTests.answer
    counts=selection_tests.NativeSelectionProducerTests.counts

    def setUp(self):
        selection_tests.NativeSelectionProducerTests.setUp(self)
        from reportlab.pdfgen.canvas import Canvas
        raw=io.BytesIO();canvas=Canvas(raw)
        canvas.drawString(40,700,'First selected local PDF page.');canvas.showPage()
        canvas.drawString(40,700,'Second page MUST NOT be implicitly selected.');canvas.save()
        self.upload=self.f.root/'selected.pdf';self.upload.write_bytes(raw.getvalue())
        self.initial.media_urls=[str(self.upload)]
        self.control=self.f.root/'mm-control';self.control.mkdir(mode=0o700)
        self.mm=MMJobStore(self.registry.root,control_root=self.control)
        self.mm.guard.initialize_live()
        from adapters.multimodal.production import MaterialRegistry
        self.registry=MaterialRegistry(self.registry.root,'owner',canonical_reads=True,recovery_guard=self.mm.guard)
        ctl=patch.object(self.f.plugin,'_material_registry',return_value=self.registry)
        ctl.start();self.addCleanup(ctl.stop)
        ctl=patch.object(self.f.plugin,'_material_projection',return_value={
            'owner':'owner','chat':'chat','mm_control_root':str(self.control)})
        ctl.start();self.addCleanup(ctl.stop)
        self.addCleanup(self.close_pending)
        self.decisions=[]
        actual=ProcessingBrokerAuthority._call
        def observe(port,operation,args):
            response=actual(port,operation,args)
            self.decisions.append((operation,deepcopy(args),deepcopy(response)))
            return response
        ctl=patch.object(ProcessingBrokerAuthority,'_call',observe);ctl.start();self.addCleanup(ctl.stop)

    def close_pending(self):
        for key,pending in list(self.slash._pending.items()):
            handler=pending['handler'];self.slash.clear(key)
            if hasattr(handler,'close'):handler.close()

    def prepare(self):
        key,pending=self.ask('document')
        self.event_a=self.answer(pending,identifier='source-selection-A-'+str(self.ask_count),suffix=' process=release')
        result=self.dispatch(self.event_a)
        self.assertTrue(result.startswith('PROCESSING pending:'),result)
        self.approval=json.loads(result.splitlines()[1])
        self.key,self.native_pending=self.pending()
        self.handler=self.native_pending['handler']
        self.lease=self.handler.lease
        self.assertEqual(self.native_pending['command'],'school-processing')
        self.assertEqual(self.counts(),(0,0,0,0))
        self.assertEqual(len(self.f.plugin._material_tasks),1)
        self.assertEqual(self.approval['binding']['material_ref']['revision'],self.event_a.message_id)
        self.assertEqual(self.approval['binding']['store_epoch'],self.mm.guard.status()['store_epoch'])
        self.assertEqual(self.approval['allowed_actions'],['release'])
        self.assertEqual(self.approval['selected_evidence'][0]['locator'],{'kind':'page','page':1})
        self.assertEqual(len(self.approval['selected_evidence']),1)
        self.assertLessEqual(self.approval['expires'],self.lease.source.expires_at)
        return self.approval

    def event_b(self,identifier=None,**changes):
        return self.f.event(identifier or 'real-native-processing-B-'+str(self.ask_count),'school process '+self.approval['nonce']+' release',**changes)

    def assert_closed(self):
        self.assertIsNone(self.lease.source.connection)
        self.assertFalse(self.f.plugin._material_tasks)
        self.assert_core_closed()

    def assert_core_closed(self):
        # Socket EOF revokes grants on the real Core reader thread.
        deadline=time.monotonic()+2
        while self.f.core.services.material_authority.grants and time.monotonic()<deadline:
            time.sleep(.01)
        self.assertFalse(self.f.core.services.material_authority.grants)
        self.assertFalse(self.f.core.services.material_authority.sources)
        self.assertFalse(self.f.core.services.material_authority.tickets)
        self.assertFalse(self.f.core.services.material_authority.manual.tickets)
        self.assertFalse(self.f.core.services.material_authority.processing.tickets)

    def test_distinct_native_b_real_processing_begin_check_release_and_selected_import_readback(self):
        self.prepare();event=self.event_b()
        result=json.loads(self.dispatch(event))
        self.assertEqual(result['native_reply']['event_id'],event.message_id)
        self.assertEqual(result['native_reply']['text'],event.text)
        self.assertEqual(result['source_reply']['event_id'],self.event_a.message_id)
        receipt=result['receipt'];self.assertEqual(receipt['status'],'partial',receipt)
        self.assertEqual(self.counts(),(1,1,0,0))
        with open_reader(self.f.core.store.db_path) as db:
            observation=json.loads(db.execute('SELECT payload_json FROM source_events').fetchone()[0])['school_observation']
            self.assertEqual(observation['material_refs'],[self.approval['binding']['material_ref']])
            self.assertEqual(len(observation['evidence_items']),1)
            self.assertEqual(observation['evidence_items'][0]['locator'],{'kind':'page','page':1})
            self.assertIn('First selected',observation['evidence_items'][0]['excerpt'])
            self.assertNotIn('Second page',json.dumps(observation))
            self.assertEqual(db.execute('SELECT receipt_id FROM receipts').fetchone()[0],receipt['data']['receipts'][0]['receipt_id'])
        self.assertIn('begin',[d[0] for d in self.decisions])
        self.assertIn('check',[d[0] for d in self.decisions])
        self.assertIn('release',[d[0] for d in self.decisions])
        begin=next(d for d in self.decisions if d[0]=='begin')
        self.assertEqual(begin[1]['envelope']['credential']['claims']['event']['event_id'],event.message_id)
        self.assertEqual(begin[1]['binding'],self.approval['binding'])
        self.assertEqual(begin[2]['allowed_actions'],['release'])
        self.assert_closed()
        self.assertIn('refused',self.dispatch(event))
        self.assertEqual(self.counts(),(1,1,0,0))

    def test_generic_framework_resolve_and_model_flags_cannot_resume(self):
        self.prepare()
        result=asyncio.run(self.slash.resolve(self.key,self.approval['nonce'],'once'))
        self.assertIn('refused',result)
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))
        self.assertFalse(self.decisions)

    def test_native_cancel_closes_suspended_source(self):
        self.prepare()
        self.assertIn('cancelled',self.dispatch(self.f.event('cancel-B','school cancel '+self.approval['nonce'])))
        self.assert_closed()
        self.assertIn('refused',self.dispatch(self.event_b()))
        self.assertEqual(self.counts(),(0,0,0,0))

    def test_stop_and_eof_while_waiting_close_source(self):
        self.prepare()
        self.assertEqual(self.dispatch(self.f.event('stop-B','/stop')),'native-stop')
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))

    def test_source_eof_while_waiting_invalidates_continuation(self):
        self.prepare();self.lease.close()
        self.assert_closed()
        self.dispatch_result=self.dispatch(self.event_b())
        self.assertTrue(any(word in self.dispatch_result for word in ('unknown','refused')))
        self.assertEqual(self.counts(),(0,0,0,0))

    def test_original_expiry_is_not_extended_and_expired_b_cannot_resume(self):
        self.prepare()
        expires=self.approval['expires']
        with patch.object(self.f.plugin.time,'time',return_value=expires+.1):
            self.assertIn('refused',self.dispatch(self.event_b()))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))
        self.assertFalse(self.decisions)

    def test_manager_timeout_and_supersession_close_without_callback(self):
        self.prepare()
        # The actual manager discards a stale confirmation before invoking it.
        self.handler=None;self.native_pending=None
        with patch.object(self.slash.time,'time',return_value=self.approval['expires']+301):
            self.assertIsNone(asyncio.run(self.slash.resolve(self.key,self.approval['nonce'],'native-processing')))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))

    def test_native_supervisor_supersession_closes_previous_invocation(self):
        self.prepare()
        replacement=self.f.event('replacement','student input document document current',
            media_urls=[str(self.upload)],media_types=['document'])
        self.assertIn('school select ',self.dispatch(replacement))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))

    def test_wrong_native_b_identity_and_nonce_never_resume(self):
        self.prepare()
        for changes in ({'user_id':'other'},{'chat_id':'other'},{'profile':'private'}):
            self.dispatch(self.event_b(identifier='wrong-'+next(iter(changes)),**changes))
        event=self.event_b('wrong-transport')
        from dataclasses import replace
        event.source._identity=replace(event.source._identity,transport_profile='other')
        self.dispatch(event)
        self.assertIn('refused',self.dispatch(self.f.event('wrong-nonce','school process wrong release')))
        self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)
        self.close_pending();self.assert_closed()

    def test_wrong_b_actions_are_not_normalized_into_approval(self):
        self.prepare();event=self.event_b();event.text=event.text.replace('release','dispatch,release')
        self.assertIn('refused',self.dispatch(event))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)

    def test_matching_native_admission_failure_closes_pending(self):
        self.prepare();self.f.runner.authorized=False
        self.assertIsNone(self.dispatch(self.event_b()))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))

    def test_busy_drain_and_pause_close_pending_before_resume(self):
        self.prepare();self.f.runner._draining=True
        self.assertIn('busy',self.dispatch(self.event_b()))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)

    def test_backend_exact_material_actions_selection_and_epoch_binding(self):
        for field in ('epoch','attempt','hash','host','task','material','actions','selection','options','nonce'):
            with self.subTest(field=field):
                self.prepare()
                changed=deepcopy(self.approval)
                if field=='epoch':changed['binding']['store_epoch']='wrong-current-epoch'
                elif field=='attempt':changed['binding']['attempt_id']='wrong-attempt'
                elif field=='hash':changed['binding']['arguments_sha256']='0'*64
                elif field=='host':changed['binding']['principal']['host']='wrong-host'
                elif field=='task':changed['binding']['principal']['task']='wrong-task'
                elif field=='material':changed['binding']['material_ref']['revision']='wrong-revision'
                elif field=='actions':changed['allowed_actions']=['dispatch','release']
                elif field=='selection':changed['selected_signatures']=[]
                elif field=='options':changed['options']={'whole_document':True}
                else:changed['nonce']='wrong-nonce'
                event=self.event_b()
                with self.assertRaises(ValueError):self.lease.source.resume_processing(changed,
                    dict(sender='owner',chat='chat',profile='secretary-school',event_id=event.message_id,text=event.text))
                self.assertIsNone(self.lease.source.connection)
                self.assert_core_closed()
                self.handler.close()
                self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)
                self.close_pending()

    def test_same_event_a_cannot_be_relabelled_as_processing_b(self):
        self.prepare();event=self.event_b()
        with self.assertRaises(ValueError):self.lease.source.resume_processing(self.approval,
            dict(sender='owner',chat='chat',profile='secretary-school',event_id=self.event_a.message_id,text=event.text))
        self.assert_core_closed();self.handler.close()
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)

    def test_actual_current_mm_epoch_change_denies_before_processing_begin(self):
        self.prepare()
        # Deterministic supervisor/rollback fault in this test-owned MM domain.
        # Native B still carries the unchanged displayed facts; live MM must deny.
        with self.mm.guard._control() as head:head['store_epoch']='superseded-epoch'
        self.assertIn('unknown',self.dispatch(self.event_b()))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)

    def test_native_pause_and_busy_gate_dispose_pending(self):
        for mode in ('paused','running'):
            self.prepare()
            if mode=='running':self.f.runner.running=True
            else:
                original=self.f.runner._hm_estop_gate
                self.f.runner._hm_estop_gate=lambda *args:'paused'
            self.assertIn('paused' if mode=='paused' else 'busy',self.dispatch(self.event_b()))
            self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)
            if mode=='running':self.f.runner.running=False
            else:self.f.runner._hm_estop_gate=original

    def test_native_manager_clear_and_replace_close_owned_handler(self):
        for mode in ('clear','register','clear_if_stale'):
            self.prepare()
            if mode=='clear':self.slash.clear(self.key)
            elif mode=='register':self.slash.register(self.key,'replacement','other',lambda choice:None)
            else:
                with patch.object(self.slash.time,'time',return_value=self.approval['expires']+301):
                    self.assertTrue(self.slash.clear_if_stale(self.key))
            self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))
            self.close_pending()

    def test_after_commit_lost_reply_stays_unknown_with_one_core_commit(self):
        actual=self.producer.invoke
        def lost(*args,**kwargs):
            result=actual(*args,**kwargs)
            self.assertEqual(result['status'],'partial',result)
            raise ConnectionError('lost reply after actual selected-document commit')
        self.producer.invoke=lost
        self.prepare();event=self.event_b()
        self.assertIn('unknown',self.dispatch(event))
        self.assertEqual(self.counts(),(1,1,0,0));self.assert_closed()
        self.assertIn('refused',self.dispatch(event))
        self.assertIn('refused',self.dispatch(self.event_a))
        self.assertEqual(self.counts(),(1,1,0,0))
        with open_reader(self.f.core.store.db_path) as db:
            row=db.execute('SELECT e.payload_json,r.receipt_id FROM source_events e JOIN receipts r ON r.event_id=e.id').fetchone()
            self.assertTrue(row['receipt_id'])
            self.assertEqual(json.loads(row['payload_json'])['school_observation']['material_refs'][0]['revision'],self.event_a.message_id)

    def test_post_commit_real_source_revocation_withholds_release(self):
        from assisthub_core.core_protocol import CoreClient
        self.prepare()
        actual=CoreClient.ingest
        def revoke(client,envelope):
            receipt=actual(client,envelope)
            payload={'binding':self.approval['source_binding']}
            event=dict(sender='owner',chat='chat',profile='secretary-school',event_id='real-revoke-after-commit',text='/stop')
            credential=self.f.signer.issue(event,'material_revoke',payload)
            result=CoreClient(self.f.root/'h.sock').material_authority('revoke',dict(payload=payload,credential=credential))
            self.assertIs(result['revoked'],True)
            return receipt
        with patch.object(CoreClient,'ingest',revoke):
            self.assertIn('unknown',self.dispatch(self.event_b()))
        self.assertEqual(self.counts(),(1,1,0,0));self.assert_closed()

    def test_original_source_control_cannot_renew_a_while_pending(self):
        self.prepare();client=self.lease.source
        original_expires=client.expires_at
        payload=dict(challenge=client.challenge,materials=[self.approval['binding']['material_ref']],actions=['read'])
        credential=client.signer.issue(client.event,'material_issue',payload)
        client._send('material_issue',payload,credential)
        with self.assertRaises(ValueError):client._receive()
        client.close()
        self.assertEqual(client.expires_at,original_expires)
        self.assert_core_closed();self.handler.close()
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)

    def test_preparation_ttl_clamps_to_remaining_original_source_ticket(self):
        now=[1000.0]
        self.f.signer.clock=lambda:now[0]
        self.f.verifier.clock=lambda:now[0]
        self.f.core.services.material_authority.verifier.clock=lambda:now[0]
        actual=MaterialSourceClient.import_selection
        def delayed(client,*args,**kwargs):
            self.assertEqual(client.expires_at,1300)
            now[0]=1298.0
            return actual(client,*args,**kwargs)
        with patch.object(self.f.plugin.time,'time',side_effect=lambda:now[0]),patch.object(
                MaterialSourceClient,'import_selection',delayed):
            self.prepare()
            self.assertEqual(self.approval['expires'],1300)
            self.assertLessEqual(self.handler.deadline-time.monotonic(),2)
            self.assertGreater(self.handler.deadline-time.monotonic(),0)
            now[0]=1301.0
            self.assertIn('refused',self.dispatch(self.event_b()))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)

    def test_auto_expiry_without_any_b_closes_owned_source_and_mm_operation(self):
        now=[1000.0]
        self.f.signer.clock=lambda:now[0]
        self.f.verifier.clock=lambda:now[0]
        self.f.core.services.material_authority.verifier.clock=lambda:now[0]
        actual=MaterialSourceClient.import_selection
        def delayed(client,*args,**kwargs):
            now[0]=1298.0
            return actual(client,*args,**kwargs)
        with patch.object(self.f.plugin.time,'time',side_effect=lambda:now[0]),patch.object(
                MaterialSourceClient,'import_selection',delayed):
            self.prepare()
            deadline=time.monotonic()+3
            while self.lease.source.connection is not None and time.monotonic()<deadline:time.sleep(.01)
            self.assert_closed()
            self.assertNotIn(self.key,self.slash._pending)
            self.assertIn('refused',self.dispatch(self.event_b()))
        self.assertFalse(self.mm.guard._head()['leases'])
        self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)

    def test_source_revocation_while_waiting_denies_real_processing_and_import(self):
        from assisthub_core.core_protocol import CoreClient
        self.prepare();payload={'binding':self.approval['source_binding']}
        event=dict(sender='owner',chat='chat',profile='secretary-school',event_id='stop-other-channel',text='/stop')
        credential=self.f.signer.issue(event,'material_revoke',payload)
        self.assertIs(CoreClient(self.f.root/'h.sock').material_authority('revoke',
            dict(payload=payload,credential=credential))['revoked'],True)
        self.assertIn('unknown',self.dispatch(self.event_b()))
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))

    def test_exact_previous_native_wrapper_upgrade_and_current_idempotence(self):
        path=self.f.native_root/'gateway/run_inbound.py';current=path.read_text()
        patcher=self.patcher
        historical=current.replace(patcher.HELPERS.replace('SCHOOL_HASH_PENDING',patcher.SCHOOL_HASH),
            patcher.PREVIOUS_HELPERS,1).replace(patcher.ADMISSION.replace('            return None',
                '            self._hm_material_callback(event, _material_snapshot, invalidate=True)\n            return None'),patcher.ADMISSION,1)
        historical=historical.replace('!= "'+patcher.SCHOOL_HASH+'"',
            '!= "3da380c81be7af3301d4bf79263fe7b36948dbca69d36a07463b694d289bfaf8"')
        self.assertEqual(patcher.patched_source(historical),current)
        self.assertEqual(patcher.patched_source(current),current)
        with self.assertRaises(ValueError):patcher.patched_source(current+'\n# drift\n')

    def test_model_tool_cannot_use_native_pending_connection_as_read_capability(self):
        self.prepare()
        tokens=self.f.runner._set_session_env(self.support.SimpleNamespace(
            source=self.event_a.source,session_key='session:chat'))
        try:
            decision=self.f.plugin.pre_tool_call('mcp__multimodal__parse_document',
                {'material_ref':self.approval['binding']['material_ref']})
            self.assertEqual(decision['action'],'block',decision)
            self.assertTrue(self.lease.native_only)
        finally:self.f.runner._clear_session_env(tokens)
        self.assertFalse(self.decisions);self.assertEqual(self.counts(),(0,0,0,0))

    def interrupted_resume(self,mode):
        from adapters.secretary_school.native_authority import NativeMaterialSource
        self.prepare()
        entered,release=threading.Event(),threading.Event()
        actual=NativeMaterialSource.read_document
        def waiting(source,*args,**kwargs):
            entered.set()
            if not release.wait(3):raise RuntimeError('owned test barrier timeout')
            return actual(source,*args,**kwargs)
        async def scenario():
            task=asyncio.create_task(self.f.runner._handle_message(self.event_b()))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,2))
                event=self.f.event('interrupt-'+mode,'/stop' if mode=='stop' else 'student input document document current')
                result=await self.f.runner._handle_message(event)
                self.assertIn('native-stop' if mode=='stop' else 'busy',result)
                self.assertIsNone(self.lease.source.connection)
            finally:release.set()
            self.assertIn('unknown',await task)
        with patch.object(NativeMaterialSource,'read_document',waiting):asyncio.run(scenario())
        self.assert_closed();self.assertEqual(self.counts(),(0,0,0,0))
        self.assertIn('begin',[d[0] for d in self.decisions])

    def test_native_stop_during_resumed_processing_closes_source_before_import(self):
        self.interrupted_resume('stop')

    def test_native_supervisor_supersession_during_resume_closes_active_source(self):
        self.interrupted_resume('supersede')

    def test_actual_feishu_text_batch_boundary_delivers_raw_b_to_native_resume(self):
        self.prepare();event=self.event_b();arrivals=[]
        async def terminal(original):
            arrivals.append(original)
            self.result=await self.f.runner._handle_message(original)
        adapter=self.f.feishu_adapter
        adapter._handle_message_with_guards=terminal
        self.assertTrue(adapter._student_text_boundary(event))
        asyncio.run(adapter._enqueue_text_event(event))
        self.assertEqual(arrivals,[event])
        self.assertEqual(json.loads(self.result)['native_reply']['event_id'],event.message_id)
        self.assertEqual(json.loads(self.result)['receipt']['status'],'partial')
        self.assertEqual(self.counts(),(1,1,0,0));self.assert_closed()
        self.assertFalse(adapter._pending_text_batches)

    def test_actual_wecom_text_batch_boundary_preserves_processing_b_identity(self):
        case=self.support.WecomAdapterIdentityTests('runTest')
        case.SNAPSHOT=__import__('pathlib').Path('/Users/run176504/.control-plane/refs/hermes-agent-hk-20261017')
        case.setUp();arrivals=[]
        adapter=case.adapter(arrivals)
        event=case.event('wecom-real-reply-B','school process bounded-nonce release')
        self.assertTrue(adapter._student_text_boundary(event))
        asyncio.run(adapter._enqueue_text_event(event))
        self.assertEqual(arrivals,[(event,event.text,'wecom-real-reply-B')])
        self.assertFalse(adapter._pending_text_batches)

    def test_gateway_lifecycle_changes_without_new_b_close_suspended_invocation(self):
        for mode in ('drain','external_drain','busy','paused'):
            self.prepare()
            original=self.f.runner._hm_estop_gate
            if mode=='paused':self.f.runner._hm_estop_gate=lambda *args:'paused'
            elif mode=='busy':self.f.runner.running=True
            else:setattr(self.f.runner,'_draining' if mode=='drain' else '_external_drain_active',True)
            deadline=time.monotonic()+2
            while self.lease.source.connection is not None and time.monotonic()<deadline:time.sleep(.01)
            self.assert_closed()
            self.assertNotIn(self.key,self.slash._pending)
            self.assertEqual(self.counts(),(0,0,0,0));self.assertFalse(self.decisions)
            self.f.runner._hm_estop_gate=original
            self.f.runner.running=False;self.f.runner._draining=False;self.f.runner._external_drain_active=False

    def test_resume_uses_existing_a_tickets_without_resigning_or_replaying_a(self):
        from adapters.secretary_school.turn_auth import TurnSigner
        self.prepare()
        issued=[]
        actual=TurnSigner.issue
        def observe(signer,event,tool,args):
            issued.append((event['event_id'],tool))
            return actual(signer,event,tool,args)
        with patch.object(TurnSigner,'issue',observe):
            result=json.loads(self.dispatch(self.event_b()))
        self.assertEqual(result['receipt']['status'],'partial',result)
        self.assertTrue(issued)
        self.assertNotIn(self.event_a.message_id,[event_id for event_id,tool in issued],issued)
        self.assertIn('processing_issue',[tool for event_id,tool in issued])
        self.assertEqual(self.counts(),(1,1,0,0));self.assert_closed()

    def test_nonprocessing_import_uses_actual_managed_registry_without_issuing_processing(self):
        key,pending=self.ask('document')
        result=json.loads(self.dispatch(self.answer(pending)))['receipt']
        self.assertEqual(result['status'],'partial',result)
        self.assertEqual(self.counts(),(1,1,0,0));self.assertFalse(self.decisions)


if __name__=='__main__':unittest.main()
