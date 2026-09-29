from assisthub_core import contracts
"""Real Core + generated file + real verifiers + fake boundary transports."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from assisthub_core.store import Store
from assisthub_core.resources import ResourceService
from adapters.ebook_acquire.service import EbookService
from adapters.ebook_acquire.mcp_server import dispatch
from adapters.ebook_acquire.sources.base import Page
from adapters.resources.tests.test_resources import FakeTransport, FakeResponse, pdf_fixture, epub_fixture, PUBLIC_IP


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=str(Path(tempfile.gettempdir()).resolve()))
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.downloads=self.root/'download'
        self.downloads.mkdir(mode=0o700)
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.addCleanup(self.store.close)
        self.core=ResourceService(self.store,'owner','frugal','chat')

    def service(self,fmt='pdf',data=None,candidate_fields=None):
        title,author=('Synthetic Book','Fixture Author') if fmt=='pdf' else ('合成测试书','测试作者')
        class Source:
            source_id='fixture'
            def search(self,*a):
                return Page([{'candidate_id':'selected','source_record_id':'fixture:'+fmt,'source_id':'fixture',
                    'title':title,'authors':[author], 'format':fmt,'filename':'selected.'+fmt,
                    'access_kind':'direct_download','download_url':'https://example.org/selected.'+fmt,'source_refs':['fixture:metadata'],**(candidate_fields or {})},
                    {'candidate_id':'unselected','source_id':'fixture','title':'Another book','authors':['Another'],
                    'format':fmt,'filename':'unselected.'+fmt,'access_kind':'direct_download',
                    'download_url':'https://example.org/unselected.'+fmt,'source_refs':['fixture:other']}])
        content=data if data is not None else pdf_fixture() if fmt=='pdf' else epub_fixture()
        response=FakeResponse(content,headers={'Content-Length':str(len(content)),
            'Content-Type':'application/pdf' if fmt=='pdf' else 'application/epub+zip'})
        transport=FakeTransport(response)
        test=self
        class Documents:
            sends=0
            def upload_document(self,body,media,did):
                test.assertFalse(test.store.conn.in_transaction)
                test.assertEqual(body,content)
                return 'uploaded'
            def send_document(self,file,chat,did):
                test.assertFalse(test.store.conn.in_transaction)
                test.assertEqual(chat,'chat')
                self.sends+=1
                return {'status':'sent','message_id':'message','evidence':{'delivery_id':did,'chat_id':chat,'message_id':'message','evidence_ref':'fixture:send'}}
        doc=Documents()
        service=EbookService(self.core,[Source()],transport=transport,
            resolver=lambda *a,**kw:[PUBLIC_IP],temp_dir=self.downloads,documents=doc)
        return service,transport,doc

    def test_english_pdf_and_chinese_epub_selected_file_to_receipt(self):
        for fmt in ('pdf','epub'):
            with self.subTest(fmt=fmt):
                service,transport,doc=self.service(fmt)
                found=service.find_ebooks({'title':'book'},'find:'+fmt)
                self.assertEqual(service.find_ebooks({'title':'book'},'find:'+fmt),found)
                artifact=service.acquire_ebook(found['request_id'],'selected',found['version'],'acquire')
                self.assertEqual(artifact['verification']['format_integrity'],'valid')
                self.assertEqual(artifact['verification']['identity_status'],'matched')
                self.assertEqual(artifact['verification']['completeness_status'],'unknown')
                self.assertEqual(len(transport.calls),1)
                self.assertNotIn('unselected',transport.calls[0][0])
                self.assertEqual(list(self.downloads.iterdir()),[])
                self.assertEqual(service.acquire_ebook(found['request_id'],'selected',found['version'],'acquire'),artifact)
                sent=service.deliver_ebook(artifact['artifact_id'],'send')
                self.assertEqual(sent['status'],'sent')
                self.assertEqual(service.deliver_ebook(artifact['artifact_id'],'new-key')['status'],'sent')
                self.assertEqual(doc.sends,1)
                self.assertEqual(self.core.call('read_delivery',{'delivery_id':sent['delivery_id']})['status'],'sent')

    def test_unverified_edition_fields_cannot_bind_edition(self):
        for fmt in ('pdf','epub'):
            for field,value in (('edition_statement','Second edition'),('script','Hans')):
                with self.subTest(format=fmt,field=field):
                    service,_,_=self.service(fmt,candidate_fields={field:value})
                    request=service.find_ebooks({'title':'book'},fmt+field)
                    artifact=service.acquire_ebook(request['request_id'],'selected',request['version'],'acquire')
                    self.assertEqual(artifact['verification']['format_integrity'],'valid')
                    self.assertEqual(artifact['verification']['identity_status'],'uncertain')
                    self.assertIsNone(artifact['edition_id'])
                    comparison=next(e for e in artifact['verification']['evidence']
                                    if e.get('check')=='metadata_comparison')
                    self.assertIn(field,comparison['missing_fields'])
                    self.assertEqual(artifact['verification']['completeness_status'],'unknown')
                    self.assertEqual(list(self.downloads.iterdir()),[])

    def test_first_edition_file_does_not_confirm_second_edition_candidate(self):
        import io
        from pypdf import PdfWriter
        writer=PdfWriter()
        writer.add_blank_page(width=72,height=72)
        writer.add_metadata({'/Title':'Synthetic Book','/Author':'Fixture Author',
                             '/Edition':'First edition'})
        output=io.BytesIO()
        writer.write(output)
        epub=epub_fixture(chapter='<html xmlns="http://www.w3.org/1999/xhtml"><head>'
            '<title>First edition</title></head><body><p>First edition</p></body></html>')
        for fmt,data in (('pdf',output.getvalue()),('epub',epub)):
            with self.subTest(format=fmt):
                service,_,_=self.service(fmt,data=data,candidate_fields={'edition_statement':'Second edition'})
                request=service.find_ebooks({'title':'book'},'edition-conflict:'+fmt)
                artifact=service.acquire_ebook(request['request_id'],'selected',request['version'],'acquire')
                self.assertEqual(artifact['verification']['identity_status'],'uncertain')
                self.assertIsNone(artifact['edition_id'])

    def test_spoof_not_adopted_and_temp_removed(self):
        service,_,_=self.service(data=b'<html>login</html>')
        r=service.find_ebooks({'title':'book'},'r')
        artifact=service.acquire_ebook(r['request_id'],'selected',r['version'],'a')
        self.assertEqual(artifact['status'],'failed')
        self.assertEqual(list(self.downloads.iterdir()),[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM resource_artifacts').fetchone()[0],0)

    def test_parser_unavailable_is_unknown_not_failed(self):
        service,_,_=self.service()
        r=service.find_ebooks({'title':'book'},'r')
        with patch('adapters.resources.pdf_verify.importlib.import_module',side_effect=ImportError):
            artifact=service.acquire_ebook(r['request_id'],'selected',r['version'],'a')
        self.assertEqual(artifact['status'],'unknown')
        self.assertEqual(list(self.downloads.iterdir()),[])

    def test_tool_arguments_do_not_accept_owner_request_key_or_path(self):
        service,_,_=self.service()
        for arg in ('owner','request_key','path','profile','chat'):
            with self.assertRaises(ValueError):
                dispatch(service,'find_ebooks',{'query':{'title':'book'},arg:'private'},trusted_request_key='host-key')
        out=dispatch(service,'find_ebooks',{'query':{'title':'book'}},trusted_request_key='host-key')
        self.assertNotIn('owner',str(out))
        self.assertNotIn('host-key',str(out))
        self.assertNotIn('download_url',str(out))

    def test_oversize_returns_resource_limit_and_no_blob(self):
        service,transport,_=self.service()
        transport.responses[0].headers['Content-Length']=str(100*1024*1024+1)
        r=service.find_ebooks({'title':'book'},'r')
        result=service.acquire_ebook(r['request_id'],'selected',r['version'],'a')
        self.assertEqual(result,{'status':'needs_user','reason':'resource_limit'})
        self.assertEqual(list(self.downloads.iterdir()),[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0],0)

    def test_cancel_during_download_cleans_without_adoption(self):
        service,transport,_=self.service()
        r=service.find_ebooks({'title':'book'},'r')
        transport.responses[0].on_read=lambda:self.core.call('cancel_request',{'request_id':r['request_id']})
        result=service.acquire_ebook(r['request_id'],'selected',r['version'],'a')
        self.assertEqual(result['reason'],'cancelled')
        self.assertEqual(list(self.downloads.iterdir()),[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM resource_artifacts').fetchone()[0],0)

    def test_truncated_transfer_not_adopted(self):
        service,transport,_=self.service()
        transport.responses[0].headers['Content-Length']='999999'
        r=service.find_ebooks({'title':'book'},'r')
        result=service.acquire_ebook(r['request_id'],'selected',r['version'],'a')
        self.assertEqual(result['reason'],'truncated')
        self.assertEqual(list(self.downloads.iterdir()),[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM resource_artifacts').fetchone()[0],0)
