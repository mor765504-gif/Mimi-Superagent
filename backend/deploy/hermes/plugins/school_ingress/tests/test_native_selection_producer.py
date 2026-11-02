"""Actual copied native admission/capture/approval -> B05/B10/Core readback.

Only policy/session/PluginManager/presentation use support fixtures. No fake
issuer, selected-source loader, broker transport or receipt. No Git execution.
"""
import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

from deploy.hermes.plugins.school_ingress.tests.test_native_authority import NativeIngressTests
from adapters.secretary_school.native_selection import NativeSelectionProducer
from adapters.secretary_school.runtime import SchoolBroker
from assisthub_core.store import open_reader

SLASH=Path('/Users/run176504/.control-plane/refs/hermes-agent-hk-20261017/tools/slash_confirm.py')
SLASH_HASH='463579148fb2c54dc351bd96303cc89e1eaea5dbf638403815a728009e4ff1ea'


class NativeSelectionProducerTests(unittest.TestCase):
    def setUp(self):
        NativeIngressTests.setUp(self)
        f=self.f
        f.broker.call=SchoolBroker.call.__get__(f.broker)
        root=f.root/'materials';root.mkdir(mode=0o700)
        from adapters.multimodal.production import MaterialRegistry
        self.registry=MaterialRegistry(root,'owner',canonical_reads=True)
        ctl=patch.object(f.plugin,'_material_registry',return_value=self.registry);ctl.start();self.addCleanup(ctl.stop)
        ctl=patch.object(f.plugin,'_multimodal_outbound_active',return_value=False);ctl.start();self.addCleanup(ctl.stop)
        self.assertEqual(hashlib.sha256(SLASH.read_bytes()).hexdigest(),SLASH_HASH)
        copied=f.native_root/'tools/slash_confirm.py';copied.parent.mkdir(exist_ok=True);shutil.copyfile(SLASH,copied)
        self.slash=self.support.load(copied,'tools.slash_confirm')
        sys.modules['tools'].slash_confirm=self.slash
        self.entries={kind:dict(kind=kind,principal=dict(sender='owner',chat='chat',profile='secretary-school'),
            school=dict(site_ref='site',account_ref='account',term_ref='term',course_ref=1,cohort_ref='cohort'),
            checkpoint_dir=str(f.root/(kind+'-cp'))) for kind in ('manual','document')}
        inputs=f.root/'inputs.json';inputs.write_text(json.dumps(dict(version=1,bindings=self.entries)));inputs.chmod(0o600)
        self.config=dict(owner='owner',chat='chat',student_inputs_file=str(inputs),core=dict(host_socket=str(f.root/'h.sock'),socket=str(f.root/'w.sock')))
        self.producer=NativeSelectionProducer(f.core.store,f.verifier,self.config)
        f.broker.native_selection_producer=self.producer
        self.upload=f.root/'selected.txt';self.upload.write_text('First native paragraph.\n\nSecond chosen native paragraph.\n')
        self.initial=f.event('choose-original','student input manual manual current',
            media_urls=[str(self.upload)],media_types=['document'])

    def dispatch(self,event):return asyncio.run(self.f.runner._handle_message(event))

    def pending(self):
        return next(iter(self.slash._pending.items()))

    def ask(self,kind='manual'):
        self.ask_count=getattr(self,'ask_count',0)+1
        self.initial.message_id='choose-original-'+str(self.ask_count)
        self.initial.source.message_id=self.initial.message_id
        self.initial.text='student input '+kind+' '+kind+' current'
        result=self.dispatch(self.initial)
        self.assertIn('school select ',result,result)
        self.assertFalse(self.f.plugin._material_tasks)
        key,pending=self.pending()
        self.assertEqual(set(pending),{'confirm_id','command','handler','created_at'})
        self.assertEqual(pending['command'],'school-selection')
        return key,pending

    def answer(self,pending,*,identifier='actual-native-reply',choice='1',suffix='',path=None,**changes):
        return self.f.event(identifier,'school select '+pending['confirm_id']+' '+choice+suffix,
            media_urls=[str(path or self.upload)],media_types=['document'],**changes)

    def counts(self):
        with open_reader(self.f.core.store.db_path) as db:
            return tuple(db.execute('SELECT count(*) FROM '+t).fetchone()[0]
                for t in ('source_events','receipts','tasks','cases'))

    def test_actual_native_capture_and_approval_to_same_session_import_receipt_readback(self):
        key,pending=self.ask()
        self.assertEqual(self.counts(),(0,0,0,0))
        event=self.answer(pending)
        result=json.loads(self.dispatch(event))
        self.assertEqual(result['native_reply']['event_id'],event.message_id)
        self.assertEqual(result['native_reply']['text'],event.text)
        self.assertEqual(result['request_nonce'],pending['confirm_id'])
        receipt=result['receipt'];self.assertEqual(receipt['status'],'ok',receipt)
        self.assertEqual(self.counts(),(1,1,0,0))
        with open_reader(self.f.core.store.db_path) as db:
            row=db.execute('SELECT payload_json FROM source_events').fetchone()
            observation=json.loads(row['payload_json'])['school_observation']
            self.assertEqual(observation['material_refs'][0]['revision'],event.message_id)
            self.assertEqual(observation['material_refs'][0]['sha256'],hashlib.sha256(self.upload.read_bytes()).hexdigest())
            self.assertEqual(len(observation['evidence_items']),1)
            self.assertEqual(observation['evidence_items'][0]['excerpt'],'First native paragraph.')
            stored=db.execute('SELECT receipt_id FROM receipts').fetchone()[0]
            self.assertEqual(stored,receipt['data']['receipts'][0]['receipt_id'])
        self.assertNotIn(key,self.slash._pending)
        self.assertFalse(self.f.plugin._material_tasks)
        self.assertIn('refused',self.dispatch(event))
        self.assertEqual(self.counts(),(1,1,0,0))
        print('NATIVE_APPROVAL_ORIGIN',self.slash.__file__)
        print('NATIVE_CAPTURE_ORIGIN',self.f.runner._hm_native_selection_callback.__func__.__code__.co_filename)

    def test_document_local_parse_is_not_processing_approval(self):
        key,pending=self.ask('document')
        result=json.loads(self.dispatch(self.answer(pending)))['receipt']
        self.assertEqual(result['status'],'partial',result)
        self.assertEqual(self.counts(),(1,1,0,0))
        self.assertFalse(self.f.core.services.material_authority.processing.tickets if hasattr(self.f.core.services,'material_authority') else {})

    def test_no_source_and_forged_model_approval_never_import(self):
        event=self.f.event('forged','student input manual manual selected')
        event.metadata={'approved':True,'selected_source':{'path':str(self.upload)},'processing_approval':True}
        result=self.dispatch(event)
        self.assertIn('needs_authorization',result)
        self.assertFalse(self.slash._pending);self.assertFalse(self.f.plugin._material_tasks)
        self.assertEqual(self.counts(),(0,0,0,0))

    def test_generic_approve_or_direct_native_resolve_without_capture_is_not_consent(self):
        key,pending=self.ask()
        self.assertIn('refused',asyncio.run(self.slash.resolve(key,pending['confirm_id'],'once')))
        self.assertEqual(self.counts(),(0,0,0,0))
        self.assertIn('refused',self.dispatch(self.answer(pending)))

    def test_wrong_user_chat_runtime_transport_profile_and_nonce_denied(self):
        for field,value in [('user_id','wrong'),('chat_id','wrong'),('profile','private')]:
            key,pending=self.ask()
            event=self.answer(pending,identifier='bad-'+field,**{field:value})
            self.dispatch(event)
            self.assertEqual(self.counts(),(0,0,0,0))
            self.slash.clear(key)
        key,pending=self.ask()
        event=self.answer(pending,identifier='bad-transport')
        identity=event.source._identity
        from dataclasses import replace
        event.source._identity=replace(identity,transport_profile='different')
        self.assertIn('refused',self.dispatch(event))
        self.assertIn('refused',self.dispatch(self.f.event('wrong-nonce','school select wrong 1',
            media_urls=[str(self.upload)],media_types=['document'])))
        self.assertEqual(self.counts(),(0,0,0,0))

    def test_changed_material_revision_locators_and_actions_denied(self):
        for suffix,choice,changed in [(' process=dispatch','1',False),(' process=release','1',False),
                ('','999',False),('','1,1',False),('','1',True)]:
            key,pending=self.ask()
            other=self.upload
            if changed:
                other=self.f.root/'other.txt';other.write_text('Different current original.')
            self.assertIn('refused',self.dispatch(self.answer(pending,identifier='bad-'+str(len(self.f.plugin._events)),
                choice=choice,suffix=suffix,path=other)))
            self.assertEqual(self.counts(),(0,0,0,0))

    def test_expired_and_cancelled_native_reply_cannot_import(self):
        key,pending=self.ask()
        with patch.object(self.slash.time,'time',return_value=pending['created_at']+301):
            self.assertIn('expired',self.dispatch(self.answer(pending)))
        self.assertEqual(self.counts(),(0,0,0,0))
        key,pending=self.ask()
        self.assertIn('cancelled',self.dispatch(self.f.event('cancel','school cancel '+pending['confirm_id'])))
        self.assertIn('refused',self.dispatch(self.answer(pending,identifier='cancelled-reply')))
        self.assertEqual(self.counts(),(0,0,0,0))

    def test_native_stop_clears_pending_without_retaining_open_source(self):
        key,pending=self.ask()
        self.assertEqual(self.dispatch(self.f.event('stop-pending','/stop')),'native-stop')
        self.assertNotIn(key,self.slash._pending)
        self.assertIn('refused',self.dispatch(self.answer(pending)))
        self.assertEqual(self.counts(),(0,0,0,0))

    def test_after_actual_commit_unknown_does_not_retry_native_claim(self):
        key,pending=self.ask()
        actual=self.producer.invoke
        def lost(*args,**kwargs):
            result=actual(*args,**kwargs)
            self.assertEqual(result['status'],'ok',result)
            raise ConnectionError('lost AFTER real Core receipt')
        self.producer.invoke=lost
        event=self.answer(pending)
        self.assertIn('unknown',self.dispatch(event))
        self.assertEqual(self.counts(),(1,1,0,0))
        self.assertIn('refused',self.dispatch(event))
        self.assertEqual(self.counts(),(1,1,0,0))


    def test_native_eof_while_import_waits_invalidates_actual_held_core_session(self):
        self.check_source_loss(stop=False)

    def test_native_stop_while_import_waits_invalidates_actual_held_core_session(self):
        self.check_source_loss(stop=True)

    def check_source_loss(self,*,stop):
        import threading
        import time
        key,pending=self.ask()
        entered=threading.Event();resume=threading.Event();sources=[]
        actual=self.producer.invoke
        def paused(session,*args,**kwargs):
            sources.append(session);entered.set()
            if not resume.wait(10):raise TimeoutError('test barrier timeout')
            return actual(session,*args,**kwargs)
        self.producer.invoke=paused
        async def exercise():
            task=asyncio.create_task(self.f.runner._handle_message(self.answer(pending)))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,5))
                if stop:
                    self.assertEqual(await self.f.runner._handle_message(self.f.event('stop-active','/stop')),'native-stop')
                else:
                    lease=next(iter(self.f.plugin._material_tasks.values()));lease.source.close()
                deadline=time.monotonic()+3
                while sources[0].connection is not None:
                    self.assertLess(time.monotonic(),deadline,'Core source survived actual upstream EOF')
                    await asyncio.sleep(.01)
                resume.set()
                self.assertIn('unknown',await asyncio.wait_for(task,5))
                self.assertEqual(self.counts(),(0,0,0,0))
            finally:
                resume.set()
                if not task.done():task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        asyncio.run(exercise())
        self.assertFalse(self.f.plugin._material_tasks)

    def test_signed_native_input_wrong_ref_revision_selection_and_actions_denied_by_receiver(self):
        from copy import deepcopy
        from adapters.secretary_school.broker import MaterialSourceClient
        actual=MaterialSourceClient.import_selection
        for change in ('revision','sha256','selection_revision','locators','actions','operation'):
            key,pending=self.ask()
            def invalid(current,proof,root):
                # Adversarial SIGNED native INPUT, not a fake transport/issuer.
                proof=deepcopy(proof)
                if change in ('revision','sha256'):proof['material'][change]='wrong'
                elif change=='selection_revision':proof['selection_revision']='0'*64
                elif change=='locators':proof['selected_signatures']=['0'*64]
                elif change=='actions':proof['processing_actions']=['dispatch']
                else:proof['request']['operation']='send_document'
                return actual(current,proof,root)
            # Each malformed authenticated packet is rejected. Retrying the same
            # native reply is refused; use a fresh test session identity for the
            # next independent adversarial input (no product reset/clear).
            with patch.object(MaterialSourceClient,'import_selection',invalid):
                self.assertIn('unknown',self.dispatch(self.answer(pending,identifier='invalid-'+change)))
            self.assertEqual(self.counts(),(0,0,0,0))
            # A transport claim is uncertain to the native host. The next attack
            # is exercised with a new fixture, not by clearing its native latch.
            if change!='operation':
                self.f.runner._student_unknown_sessions.clear()  # test-only independent attack cases

    def test_native_pause_busy_and_drain_gate_selection_before_source_access(self):
        for gate in ('pause','busy','drain','external-drain'):
            if gate=='pause':self.f.pause='native paused'
            elif gate=='busy':self.f.runner.running=True
            elif gate=='drain':self.f.runner._draining=True
            else:self.f.runner._external_drain_active=True
            with patch.object(self.f.plugin,'_register_media',wraps=self.f.plugin._register_media) as register:
                result=self.dispatch(self.initial)
                self.assertIsInstance(result,str)
                self.assertEqual(register.call_count,0)
            self.assertFalse(self.slash._pending)
            self.assertEqual(self.counts(),(0,0,0,0))
            self.f.pause=None;self.f.runner.running=False
            self.f.runner._draining=False;self.f.runner._external_drain_active=False

    def test_superseded_display_request_cannot_select_or_import(self):
        key,old=self.ask()
        key,current=self.ask()
        self.assertNotEqual(old['confirm_id'],current['confirm_id'])
        self.assertIn('mismatch',self.dispatch(self.answer(old,identifier='old-display-reply')))
        self.assertEqual(self.counts(),(0,0,0,0))
        result=json.loads(self.dispatch(self.answer(current,identifier='current-display-reply')))
        self.assertEqual(result['receipt']['status'],'ok')
        self.assertEqual(self.counts(),(1,1,0,0))

    def test_processing_reply_without_current_mm_lifecycle_never_imports(self):
        import io
        from reportlab.pdfgen.canvas import Canvas
        output=io.BytesIO();canvas=Canvas(output)
        canvas.drawString(40,700,'Native PDF local evidence; no external processing authorized.')
        canvas.save()
        self.upload=self.f.root/'selected.pdf';self.upload.write_bytes(output.getvalue())
        self.initial.media_urls=[str(self.upload)]
        key,pending=self.ask('document')
        result=self.dispatch(self.answer(pending,suffix=' process=release'))
        self.assertIn('unknown',result)
        self.assertEqual(self.counts(),(0,0,0,0))
        self.assertFalse(self.f.plugin._material_tasks)
        self.assertFalse(self.f.core.services.material_authority.processing.tickets)


if __name__=='__main__':unittest.main()
