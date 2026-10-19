"""Native plugin unit contract plus separate real broker/Core host gate.

Unit tests replace only transport to inspect native admission/signing/result
semantics. HostNativeTests calls the real BrokerClient with real socket servers.
Neither class certifies the separately owned E installed-helper/hash gate.
"""
import asyncio
import copy
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from adapters.secretary_school.tests.test_student_ics_input import InputFixture,calendar,master,exception


def plugin():
    name='b07_loaded_school_ingress'
    path=Path(__file__).resolve().parents[1]/'__init__.py'
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module
    spec.loader.exec_module(module)
    return module


class NativeFixture:
    def setup_native(self, socket_path='unit-only.sock'):
        self.plugin=plugin();self.addCleanup(lambda:sys.modules.pop(self.plugin.__name__,None))
        self.source=SimpleNamespace(platform=SimpleNamespace(value='feishu'),profile='school',
            user_id='owner',chat_id='chat',message_id='native-first')
        self.native=SimpleNamespace(text='student input ics school',source=self.source,message_id='native-first',
            internal=False,allow_gateway_control=True,media_urls=[],media_types=[])
        self.who=dict(sender='owner',chat='chat',profile='secretary-school',event_id='native-first')
        self.signer=TurnSigner(b'i'*32,owner='owner',chat='chat')
        for name,value in (('binding',dict(SCHOOL_OWNER_ID='owner',SCHOOL_CHAT_ID='chat',SCHOOL_BROKER_SOCKET=str(socket_path))),
                ('signer',self.signer),('session_identity',self.who),('_native_profile','school')):
            control=patch.object(self.plugin,name,return_value=value);control.start();self.addCleanup(control.stop)

    def admit(self, event_id=None):
        if event_id is not None:
            self.native.message_id=event_id;self.source.message_id=event_id;self.who['event_id']=event_id
        record=dict(self.who,text=self.native.text)
        self.plugin._register_student_event(self.native,record)

    def invoke(self):
        return asyncio.run(self.plugin.pre_command(surface='gateway',command='student',
            native_student_event=self.native,native_student_admitted=True))


class NativeUnitTests(NativeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_native();self.calls=[]
        self.verifier=TurnVerifier(b'i'*32,owner='owner',chat='chat')
        from adapters.secretary_school.ics_provider import ICSProvider
        env=ICSProvider(calendar(master()),site_ref='site',account_ref='account',term_ref='T2',
            course_ref=41,cohort_ref='B').read_timetable().envelopes('calendar','2026-10-18T00:00:00Z')[0]
        self.receipt=dict(receipt_id='unit-only-receipt',idempotency_key=env['idempotency_key'],
            status='accepted',content_hash=env['content_hash'],recorded_at='2026-10-18T00:00:00Z',detail=None)
        self.response=dict(status='ok',data=dict(receipts=[self.receipt],unchanged=0,stale=0),gaps=[])

    def transport(self):
        from adapters.secretary_school.broker import BrokerClient
        async def call(client,name,args,credential):
            event=self.verifier.verify(credential,name,args)
            self.calls.append((name,args,event));return copy.deepcopy(self.response)
        return patch.object(BrokerClient,'call',call)

    def test_admitted_native_signs_original_event_once_and_keeps_receipt(self):
        self.admit()
        with self.transport():
            result=self.invoke();again=self.invoke()
        self.assertEqual(result.state,'completed');self.assertEqual(again,result)
        self.assertEqual(result.receipt,self.response)
        self.assertEqual(self.calls,[('import_student_ics',{'input_selector':'school'},dict(self.who,text=self.native.text))])

    def test_partial_keeps_verified_receipt_unknown_without_retry(self):
        self.response['status']='partial';self.response['gaps']=['student_input_core_unavailable'];self.admit()
        with self.transport():result=self.invoke();again=self.invoke()
        self.assertEqual(result.state,'unknown');self.assertEqual(result.receipt,self.response)
        self.assertEqual(again,result);self.assertEqual(len(self.calls),1)

    def test_malformed_response_and_transport_loss_never_complete_or_retry(self):
        self.admit();self.response['data']['unchanged']=True
        with self.transport():
            self.assertEqual(self.invoke().state,'unknown');self.assertEqual(self.invoke().state,'unknown')
        self.assertEqual(len(self.calls),1)
        self.admit('transport-loss')
        from adapters.secretary_school.broker import BrokerClient
        with patch.object(BrokerClient,'call',side_effect=TimeoutError('injected')) as call:
            self.assertEqual(self.invoke().state,'unknown');self.assertEqual(self.invoke().state,'unknown')
            self.assertEqual(call.call_count,1)

    def test_missing_admission_wrong_source_and_media_never_sign(self):
        with self.transport():self.assertEqual(self.invoke().state,'refused')
        self.admit()
        for obj,key,value in ((self.source,'user_id','foreign'),(self.source,'chat_id','foreign'),
                (self.source,'profile','other'),(self.source,'message_id','other'),
                (self.native,'allow_gateway_control',False),(self.native,'internal',True),
                (self.native,'media_urls',['untrusted'])):
            old=getattr(obj,key);setattr(obj,key,value)
            with self.subTest(key=key),self.transport():self.assertEqual(self.invoke().state,'refused')
            setattr(obj,key,old)
        self.assertEqual(self.calls,[])

    def test_learning_hook_does_not_execute_native_ics(self):
        from adapters.secretary_school.broker import BrokerClient
        with patch.object(self.plugin,'_current_event',return_value=dict(self.who,text=self.native.text)), \
                patch.object(BrokerClient,'call_sync',side_effect=AssertionError('pre-LLM effect forbidden')) as call:
            result=self.plugin._learning_context()
        call.assert_not_called();self.assertIn('no pre-LLM effect',result['context'])


class HostNativeTests(InputFixture,NativeFixture,unittest.TestCase):
    """Host-only loaded callback -> actual signed broker -> actual Core host IPC."""
    def setup_core(self):
        from adapters.secretary_school.tests.test_student_ics_input import HostSocketTests
        HostSocketTests.setup_core(self)

    def setup_broker(self):
        from adapters.secretary_school.tests.test_student_ics_input import HostSocketTests
        HostSocketTests.setup_broker(self)
        self.setup_native(self.root/'b.sock')

    def test_native_update_cancel_replay_actual_receipts(self):
        self.admit();first=self.invoke();self.assertEqual(first.state,'completed',first)
        self.assert_receipts(first.receipt);self.assertEqual(self.counts(),(2,2,0,0,0))
        self.write_ics(calendar(master(2),exception()));self.admit('native-update')
        self.assertEqual(self.invoke().state,'completed');self.assertEqual(self.counts(),(4,4,0,0,0))
        self.write_ics(calendar(master(2),exception(4,cancel=True)));self.admit('native-cancel')
        cancelled=self.invoke();self.assertEqual(cancelled.state,'completed');self.assert_receipts(cancelled.receipt)
        before=self.counts();self.assertEqual(before,(5,5,0,0,0))
        self.admit('native-first');self.assertEqual(self.invoke(),first);self.assertEqual(self.counts(),before)
        # Cold native admission with a fresh turncap must read durable original
        # intent; it must not parse the now-cancelled source as the original.
        self.plugin._events.clear();self.plugin._results.clear();self.admit('native-first')
        self.assertEqual(self.invoke().receipt,first.receipt);self.assertEqual(self.counts(),before)

    def test_native_partial_actual_receipt_stays_unknown(self):
        from assisthub_core.core_protocol import CoreUnavailable
        ingest=self.core_client.ingest;calls=[]
        def interrupted(envelope):
            calls.append(envelope)
            if len(calls)==2:raise CoreUnavailable('injected second send failure')
            return ingest(envelope)
        self.admit()
        with patch.object(self.core_client,'ingest',side_effect=interrupted):result=self.invoke()
        self.assertEqual(result.state,'unknown');self.assertEqual(result.receipt['status'],'partial')
        self.assert_receipts(result.receipt);self.assertEqual(self.counts(),(1,1,0,0,0))
        self.assertEqual(self.invoke(),result);self.assertEqual(self.counts(),(1,1,0,0,0))


if __name__=='__main__':unittest.main()
