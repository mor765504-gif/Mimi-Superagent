"""Loaded plugin -> broker -> real consumer/port -> real Store/readback.

Only broker transport is replaced by an in-process call; current authority and
native release remain explicitly injected fixtures (no live provider/issuer).
"""
import asyncio
from unittest.mock import patch
import unittest

from adapters.secretary_school.broker import BrokerClient
from adapters.secretary_school.tests.test_student_input_wiring import WiringFixture, KINDS
from deploy.hermes.plugins.school_ingress.tests.test_student_ics_ingress import NativeFixture


class SelectionIngressTests(WiringFixture, NativeFixture, unittest.TestCase):
    def setUp(self):
        WiringFixture.setUp(self)
        self.setup_native()
        # NativeFixture config/admission stays real; align synthetic signing key.
        self.signer.key=b'w'*32
        self.calls=[]

    def native_kind(self,kind):
        event=self.events[kind]
        self.native.text=event['text']
        self.admit(event['event_id'])

    def transport(self):
        async def call(client,name,args,credential):
            self.calls.append((name,args))
            return await self.broker.call(name,args,credential)
        return patch.object(BrokerClient,'call',call)

    def test_manual_plugin_broker_consumer_port_store_actual_receipt(self):
        self.assert_success('manual')

    def test_document_plugin_broker_consumer_port_store_actual_receipt(self):
        self.assert_success('document')

    def test_document_partial_is_terminal_unknown_retains_receipt_and_never_retries(self):
        self.context.side_effect=lambda selected,**kw:dict(mm_port=self.mm,invocation_ref=object(),
            coverage={'status':'partial','scope':'course:1'},options={},processing=None)
        self.native_kind('document')
        with patch.object(self.client,'ingest',wraps=self.client.ingest) as ingest,self.transport():
            result=self.invoke();again=self.invoke()
        self.assertEqual(result.state,'unknown',result)
        self.assertEqual(result.receipt['status'],'partial')
        self.assertEqual(result.receipt['gaps'],['document_coverage_partial'])
        self.assertEqual(again,result);self.assertEqual(ingest.call_count,1)
        self.assertEqual(self.calls,[('import_student_document',dict(school_selector='document',selector='selected'))])
        receipt=result.receipt['data']['receipts'][0]
        row=self.store.conn.execute('SELECT e.content_hash,e.idempotency_key,r.status '
            'FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=?',
            (receipt['receipt_id'],)).fetchone()
        self.assertEqual(tuple(row),(receipt['content_hash'],receipt['idempotency_key'],receipt['status']))
        self.assertEqual(self.counts(),(1,1,0,0,0))

    def assert_success(self,kind):
        self.native_kind(kind)
        with self.transport():
            result=self.invoke();again=self.invoke()
        self.assertEqual(result.state,'completed',result)
        self.assertEqual(result.receipt['status'],'ok');self.assertEqual(again,result)
        self.assertEqual(self.calls,[('import_student_'+kind,dict(school_selector=kind,selector='selected'))])
        receipt=result.receipt['data']['receipts'][0]
        row=self.store.conn.execute('SELECT e.content_hash,e.idempotency_key,r.status '
            'FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=?',
            (receipt['receipt_id'],)).fetchone()
        self.assertEqual(tuple(row),(receipt['content_hash'],receipt['idempotency_key'],receipt['status']))
        self.assertEqual(self.counts(),(1,1,0,0,0))

    def test_unknown_is_terminal_with_gaps_and_never_retries(self):
        self.authority.active=False
        for kind in KINDS:
            self.native_kind(kind)
            with self.transport():
                result=self.invoke();again=self.invoke()
            self.assertEqual(result.state,'unknown',result)
            self.assertEqual(result.receipt['status'],'unknown')
            self.assertIsNone(result.receipt['data']);self.assertTrue(result.receipt['gaps'])
            self.assertEqual(again,result)
        self.assertEqual(len(self.calls),2);self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_uncertain_ingest_is_terminal_once_in_plugin_and_port(self):
        for kind in KINDS:
            self.native_kind(kind)
            with patch.object(self.client,'ingest',side_effect=TimeoutError('uncertain')) as ingest, self.transport():
                result=self.invoke();again=self.invoke()
            self.assertEqual(result.state,'unknown');self.assertEqual(result.receipt['status'],'unknown')
            self.assertEqual(again,result);self.assertEqual(ingest.call_count,1)
        self.assertEqual(len(self.calls),2);self.assertEqual(self.counts(),(0,0,0,0,0))


if __name__=='__main__':unittest.main()
