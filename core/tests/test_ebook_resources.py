import tempfile
import unittest
from pathlib import Path
from assisthub_core.store import Store
from assisthub_core.resources import ResourceService, ResourceError
from adapters.ebook_acquire.delivery import Delivery

SQL=Path(__file__).parents[1]/'assisthub_core/migrations_pending/ebook_resources.sql'


def candidate(cid='one'):
    return {'candidate_id':cid,'access_kind':'direct_download','download_url':'https://example.org/book.pdf',
            'source_refs':['fixture:book'],'format':'pdf','filename':'book.pdf','title':'测试书',
            'authors':['作者'],'edition_id':'edition:fixture'}


def verification():
    return {'format_integrity':'valid','identity_status':'uncertain','completeness_status':'unknown','evidence':['fixture:parser']}


class Resources(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.assertEqual(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'8')
        self.store.conn.executescript(SQL.read_text())
        self.core=ResourceService(self.store,'owner','frugal','chat')

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def start(self,key='r',core=None):
        return (core or self.core).call('start_ebook_request',{'request_key':key,'query':{'title':'测试书'}})

    def prepare(self,key='r',core=None):
        core=core or self.core
        r=self.start(key,core)
        r=core.call('record_candidates',{'request_id':r['request_id'],'expected_version':r['version'],
            'candidates':[candidate()],'sources':[{'source_id':'fixture','status':'ok'}],'status':'ok'})
        a=core.call('prepare_acquisition',{'request_id':r['request_id'],'candidate_id':'one',
            'expected_candidate_version':r['version'],'request_key':'a'})
        return r,a

    def adopt(self,key='r',core=None):
        core=core or self.core
        r,a=self.prepare(key,core)
        artifact=core.call('adopt_artifact',{'acquisition_id':a['acquisition_id'],'content':b'%PDF-local-fixture',
            'media_type':'application/pdf','verification':verification()})
        return r,a,artifact

    def test_scopes_and_idempotency(self):
        r=self.start()
        self.assertEqual(r,self.start())
        for other in (ResourceService(self.store,'other','frugal','chat'),ResourceService(self.store,'owner','school','chat')):
            with self.assertRaises(ResourceError):
                other.call('read_ebook_request',{'request_id':r['request_id']})
            self.assertNotEqual(other.call('start_ebook_request',{'request_key':'r','query':{'title':'测试书'}})['request_id'],r['request_id'])
        with self.assertRaises(ResourceError):
            self.core.call('start_ebook_request',{'request_key':'r','query':{'title':'different'}})
        with self.assertRaises(ResourceError):
            self.core.call('read_ebook_request',{'request_id':r['request_id'],'owner':'other'})

    def test_version_snapshot_and_late_adoption(self):
        r,a=self.prepare()
        newer=self.core.call('record_candidates',{'request_id':r['request_id'],'expected_version':r['version'],
            'candidates':[candidate('new')],'sources':[],'status':'partial'})
        self.assertEqual(newer['version'],3)
        with self.assertRaisesRegex(ResourceError,'version_conflict'):
            self.core.call('record_candidates',{'request_id':r['request_id'],'expected_version':2,'candidates':[],'sources':[]})
        with self.assertRaisesRegex(ResourceError,'version_conflict'):
            self.core.call('adopt_artifact',{'acquisition_id':a['acquisition_id'],'content':b'x','media_type':'application/pdf','verification':verification()})
        history=self.core.call('read_ebook_request',{'request_id':r['request_id'],'view':'history'})
        self.assertEqual(len(history['history']),2)
        self.assertEqual(list((self.root/'blobs').iterdir()),[])

    def test_bytes_dedup_does_not_grant_authorization(self):
        r,a,artifact=self.adopt()
        other=ResourceService(self.store,'other','frugal','other-chat')
        _,_,second=self.adopt(core=other)
        self.assertEqual(artifact['sha256'],second['sha256'])
        self.assertNotEqual(artifact['artifact_id'],second['artifact_id'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0],1)
        self.assertEqual(len(list((self.root/'blobs').iterdir())),1)
        with self.assertRaises(ResourceError):
            other.artifact_content(artifact['artifact_id'])
        with self.assertRaises(ResourceError):
            other.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'send'})
        replay=self.core.call('adopt_artifact',{'acquisition_id':a['acquisition_id'],'content':b'%PDF-local-fixture',
            'media_type':'application/pdf','verification':verification()})
        self.assertEqual(replay,artifact)

    def test_cancel_during_blob_io_fences_adoption(self):
        r,a=self.prepare()
        put=self.store.put_blob
        def cancel(data,media):
            self.assertFalse(self.store.conn.in_transaction)
            ref=put(data,media)
            self.core.call('cancel_request',{'request_id':r['request_id']})
            return ref
        self.store.put_blob=cancel
        with self.assertRaisesRegex(ResourceError,'cancelled'):
            self.core.call('adopt_artifact',{'acquisition_id':a['acquisition_id'],'content':b'bytes','media_type':'application/pdf','verification':verification()})
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM resource_artifacts').fetchone()[0],0)

    def test_cancel_blocks_delivery_and_late_results(self):
        r,a,artifact=self.adopt()
        self.core.call('cancel_request',{'request_id':r['request_id']})
        with self.assertRaises(ResourceError):
            self.core.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'send'})
        with self.assertRaises(ResourceError):
            self.core.call('adopt_artifact',{'acquisition_id':a['acquisition_id'],'content':b'bytes','media_type':'application/pdf','verification':verification()})
        self.assertEqual(self.core.call('read_artifact',{'artifact_id':artifact['artifact_id']})['artifact_id'],artifact['artifact_id'])

    def test_unknown_persists_across_restart_and_keys(self):
        _,_,artifact=self.adopt()
        d=self.core.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'send'})
        self.assertEqual(d['status'],'unknown')
        self.store.close()
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.core=ResourceService(self.store,'owner','frugal','chat')
        again=self.core.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'new'})
        self.assertFalse(again['claimed'])
        self.assertEqual(again['delivery_id'],d['delivery_id'])
        with self.assertRaises(ResourceError):
            self.core.call('record_delivery',{'delivery_id':d['delivery_id'],'status':'sent','message_id':'invented'})
        with self.assertRaises(ResourceError):
            self.core.call('record_delivery',{'delivery_id':d['delivery_id'],'status':'failed'})
        evidence={'delivery_id':d['delivery_id'],'chat_id':'chat','evidence_ref':'fixture:readback','message_id':'message'}
        sent=self.core.call('record_delivery',{'delivery_id':d['delivery_id'],'status':'sent','message_id':'message','evidence':evidence})
        self.assertEqual(sent['status'],'sent')
        self.assertEqual(sent['device_opened'],'unknown')

    def test_send_port_cancel_and_unknown_no_retry(self):
        r,_,artifact=self.adopt()
        test=self
        class Documents:
            sends=0
            def upload_document(self,*args):
                test.assertFalse(test.store.conn.in_transaction)
                return 'file'
            def send_document(self,*args):
                test.assertFalse(test.store.conn.in_transaction)
                self.sends+=1
                raise TimeoutError()
        doc=Documents()
        delivery=Delivery(self.core,doc)
        self.assertEqual(delivery.deliver(artifact['artifact_id'],'send')['status'],'unknown')
        delivery.deliver(artifact['artifact_id'],'different')
        self.assertEqual(doc.sends,1)
        r2,_,art2=self.adopt('r2')
        def cancel_upload(*args):
            self.core.call('cancel_request',{'request_id':r2['request_id']})
            return 'file'
        doc.upload_document=cancel_upload
        delivery.deliver(art2['artifact_id'],'send')
        self.assertEqual(doc.sends,1)

    def test_reject_arbitrary_chat_and_invalid_format(self):
        _,a,artifact=self.adopt()
        with self.assertRaises(ResourceError):
            self.core.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'send','target':'another_chat'})
        with self.assertRaises(ResourceError):
            self.core.call('adopt_artifact',{'acquisition_id':a['acquisition_id'],'content':b'html','media_type':'application/pdf',
                'verification':dict(verification(),format_integrity='invalid')})

    def test_adoption_metadata_and_acquisition_key_conflict(self):
        r,a=self.prepare()
        repeat=self.core.call('prepare_acquisition',{'request_id':r['request_id'],'candidate_id':'one','expected_candidate_version':2,'request_key':'a'})
        self.assertEqual(a,repeat)
        with self.assertRaises(ResourceError):
            self.core.call('prepare_acquisition',{'request_id':r['request_id'],'candidate_id':'other','expected_candidate_version':2,'request_key':'a'})
        result=self.core.call('adopt_artifact',{'acquisition_id':a['acquisition_id'],'content':b'fixture','media_type':'application/pdf','verification':verification()})
        self.assertIsNone(result['edition_id'])
        self.assertEqual(result['verification']['completeness_status'],'unknown')

    def test_all_non_direct_access_kinds_need_user_and_no_acquisition(self):
        for kind in ('borrow','preview','purchase','login_required','metadata_only','unknown'):
            r=self.start(kind)
            r=self.core.call('record_candidates',{'request_id':r['request_id'],'expected_version':1,
                'candidates':[dict(candidate(),access_kind=kind)],'sources':[]})
            outcome=self.core.call('prepare_acquisition',{'request_id':r['request_id'],'candidate_id':'one',
                'expected_candidate_version':r['version'],'request_key':'a'})
            self.assertEqual(outcome['status'],'needs_user')
            self.assertEqual(outcome['access_kind'],kind)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM resource_acquisitions').fetchone()[0],0)

    def test_wrong_readback_scope_and_negative_reconciliation(self):
        _,_,artifact=self.adopt()
        d=self.core.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'send'})
        evidence={'delivery_id':d['delivery_id'],'chat_id':'wrong','evidence_ref':'fixture:readback','outcome':'not_delivered'}
        with self.assertRaises(ResourceError):
            self.core.call('record_delivery',{'delivery_id':d['delivery_id'],'status':'failed','evidence':evidence})
        evidence['chat_id']='chat'
        self.core.call('record_delivery',{'delivery_id':d['delivery_id'],'status':'failed','evidence':evidence})
        retry=self.core.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'explicit-retry'})
        self.assertTrue(retry['claimed'])
        self.assertNotEqual(retry['delivery_id'],d['delivery_id'])

    def test_blob_read_detects_tampering(self):
        _,_,artifact=self.adopt()
        (self.root/'blobs'/artifact['sha256']).write_bytes(b'tampered')
        with self.assertRaisesRegex(ResourceError,'blob_integrity_failed'):
            self.core.artifact_content(artifact['artifact_id'])

    def test_mismatched_book_cannot_be_delivered(self):
        _,a=self.prepare()
        artifact=self.core.call('adopt_artifact',{'acquisition_id':a['acquisition_id'],'content':b'wrong-book',
            'media_type':'application/pdf','verification':dict(verification(),identity_status='mismatch')})
        with self.assertRaisesRegex(ResourceError,'identity_mismatch'):
            self.core.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'send'})
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM resource_deliveries').fetchone()[0],0)

    def test_cancelled_unknown_can_reconcile_without_resend(self):
        r,_,artifact=self.adopt()
        d=self.core.call('claim_delivery',{'artifact_id':artifact['artifact_id'],'request_key':'send'})
        self.core.call('cancel_request',{'request_id':r['request_id']})
        with self.assertRaises(ResourceError):
            self.core.call('check_delivery',{'delivery_id':d['delivery_id']})
        class Documents:
            def readback(self,did,chat):
                return {'status':'sent','message_id':'already-sent','evidence':{'delivery_id':did,'chat_id':chat,
                        'message_id':'already-sent','evidence_ref':'fixture:after-cancel'}}
            def send_document(self,*args):
                raise AssertionError('must not resend')
        outcome=Delivery(self.core,Documents()).reconcile(d['delivery_id'])
        self.assertEqual(outcome['status'],'sent')
        self.assertEqual(outcome['device_opened'],'unknown')
        wrong=ResourceService(self.store,'owner','frugal','wrong-chat')
        with self.assertRaises(ResourceError):
            wrong.call('delivery_readback_target',{'delivery_id':d['delivery_id']})
