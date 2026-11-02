import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

from adapters.moodle_gateway.node_client import NodeGatewayClient
from adapters.moodle_gateway.runtime import runtime_factory
from adapters.moodle_gateway.tests.fakes import host_context
from assisthub_core.store import Store, open_reader
from assisthub_core.tools.registry import ToolContext, call_tool

ROOT=Path(__file__).resolve().parents[3]
REF=dict(site_ref='https://moodle.example.test',account_ref='42',course_id=41,kind='course_module',object_id=71)
DOCX='application/vnd.openxmlformats-officedocument.wordprocessingml.document'

def docx_bytes(xml=None):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr('word/document.xml',xml or '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Synthetic document paragraph one.</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Table paragraph two.</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
    return out.getvalue()

def pdf_bytes(blank=False,encrypted=False,texts=('Synthetic report page one.','Synthetic report page two.')):
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject
    writer=PdfWriter()
    for text in texts:
        page=writer.add_blank_page(width=200,height=200)
        if not blank:
            font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
            page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
            stream=DecodedStreamObject();stream.set_data(('BT /F1 12 Tf 10 100 Td ('+text+') Tj ET').encode())
            page[NameObject('/Contents')]=writer._add_object(stream)
            page.compress_content_streams()
    if encrypted:writer.encrypt('synthetic-password')
    out=io.BytesIO();writer.write(out);return out.getvalue()

class ResourceReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.config=host_context(self.root)
        self.config.update(site_ref=REF['site_ref'],account_ref=REF['account_ref'],core_socket=str(self.root/'worker'),core_host_socket=str(self.root/'host'))
        Path(self.config['staging_dir']).mkdir(mode=0o700)
        cookies=[dict(name='MoodleSession',value='SYNTHETIC_COOKIE',domain='moodle.example.test',hostOnly=True,path='/',secure=True,httpOnly=True,expires=-1)]
        self.auth=self.root/'auth.json';self.auth.write_text(json.dumps(dict(version=1,origin=REF['site_ref'],userid=42,sesskey='synthetic',cookies=cookies)));self.auth.chmod(0o600)
        self.env=dict(PATH=os.environ['PATH'],ASSISTHUB_MATERIAL_STAGING_DIR=self.config['staging_dir'],MOODLE_GATEWAY_AUTH_STATE_REF=str(self.auth),MOODLE_GATEWAY_BASE_URL=REF['site_ref'])
        self.store=Store(self.root/'db',self.root/'blobs');self.addCleanup(self.store.close)

    def read(self,raw,mode='redirect',freshness='current',mime='application/pdf'):
        env=dict(PATH=os.environ['PATH'],SYNTHETIC_AUTH_REF=str(self.auth),SYNTHETIC_EXPORT_DIR=self.config['staging_dir'],SYNTHETIC_RESOURCE_MODE=mode,SYNTHETIC_PDF_B64=base64.b64encode(raw).decode(),SYNTHETIC_MIME=mime)
        node=NodeGatewayClient(['node',str(ROOT/'attendance/moodle/gateway/tests/fixtures/resource_wire_cli.mjs')],env=env)
        service=runtime_factory(self.config,environ=self.env,node=node)(self.store,owner_ref='synthetic-owner',scope='shared')
        ctx=ToolContext(lambda:open_reader(self.store.db_path),{},owner_ref='synthetic-owner',moodle_gateway=service)
        return call_tool('read_moodle',{'object_ref':REF,'freshness':freshness},ctx)

    def test_resource_original_is_adopted_and_pdf_pages_reach_named_tool_and_cache(self):
        raw=pdf_bytes();response=self.read(raw)
        self.assertEqual(response['status'],'ok',response)
        self.assertIn('Synthetic report page one.',response['data']['text'])
        pages=response['data']['extracted_files'][0]['pages']
        self.assertEqual([p['page'] for p in pages],[1,2]);self.assertIn('page two',pages[1]['text'])
        sha=hashlib.sha256(raw).hexdigest()
        self.assertEqual(response['evidence'][0]['blob_ref'],'blob:'+sha)
        self.assertEqual((Path(self.store.blob_dir)/sha).read_bytes(),raw)
        self.assertEqual(self.read(raw,freshness='cached')['data'],response['data'])
        self.assertNotIn('SYNTHETIC_SIGNED_SECRET',json.dumps(response));self.assertNotIn(str(self.root),json.dumps(response))

    def test_resource_wrapper_reaches_same_text_path(self):
        response=self.read(pdf_bytes(),mode='wrapper')
        self.assertEqual(response['status'],'ok',response);self.assertIn('page one',response['data']['text'])

    def test_docx_resource_returns_body_and_table_paragraphs_and_cache(self):
        raw=docx_bytes();value=self.read(raw,mime=DOCX)
        self.assertEqual(value['status'],'ok',value)
        parsed=value['data']['extracted_files'][0]
        self.assertEqual(parsed['pages'],[],'DOCX has no reliable physical page numbers')
        self.assertEqual([p['paragraph'] for p in parsed['paragraphs']],[1,2])
        self.assertIn('Table paragraph two.',value['data']['text'])
        self.assertEqual(self.read(raw,mime=DOCX,freshness='cached')['data'],value['data'])
        self.assertEqual(value['evidence'][0]['sha256'],hashlib.sha256(raw).hexdigest())

    def test_docx_refuses_dtd_and_limits_decompression_and_text(self):
        from types import SimpleNamespace
        from adapters.moodle_gateway.pdf_text import extract_docx
        from adapters.moodle_gateway.tests.fakes import evidence
        def parse(raw,**limits):
            sha=hashlib.sha256(raw).hexdigest();ev=dict(evidence(sha,'blob:'+sha),mime=DOCX)
            return extract_docx(SimpleNamespace(read_blob=lambda ref:raw),ev,**limits)
        self.assertEqual(parse(docx_bytes('<!DOCTYPE document [<!ENTITY x "secret">]><document/>'))['reason'],'docx_parse_failed')
        utf16='<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE w:document [<!ENTITY payload "MUST_NOT_RESOLVE">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>&payload;</w:t></w:r></w:p></w:body></w:document>'
        for encoding in ('utf-16','utf-16-be','utf-16-le'):
            with self.subTest(encoding=encoding):
                self.assertEqual(parse(docx_bytes(utf16.replace('UTF-16',encoding.upper()).encode(encoding)))['reason'],'docx_parse_failed')
        self.assertEqual(parse(docx_bytes('<broken>'))['reason'],'docx_parse_failed')
        huge=docx_bytes('<document>'+('A'*(16*1024*1024))+'</document>')
        self.assertLess(len(huge),20000)
        self.assertEqual(parse(huge)['reason'],'docx_parse_budget_exceeded')
        bounded=parse(docx_bytes(),max_chars=6)
        self.assertEqual(bounded['reason'],'docx_text_budget_exceeded')
        self.assertEqual(sum(len(p['text']) for p in bounded['paragraphs']),6)

    def test_docx_extra_parts_and_blank_body_report_honest_gaps(self):
        raw=io.BytesIO(docx_bytes())
        with zipfile.ZipFile(raw,'a') as archive:archive.writestr('word/header1.xml','<header/>')
        value=self.read(raw.getvalue(),mime=DOCX)
        self.assertEqual(value['status'],'unknown',value)
        self.assertEqual(value['data']['extracted_files'][0]['reason'],'docx_additional_parts_not_extracted')
        self.assertIn('Table paragraph two.',value['data']['text'])
        blank=docx_bytes('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p/></w:body></w:document>')
        value=self.read(blank,mime=DOCX)
        self.assertEqual(value['status'],'unknown',value)
        self.assertEqual(value['data']['extracted_files'][0]['reason'],'docx_no_extractable_text')
        self.assertTrue(value['evidence'])

    def test_blank_and_encrypted_pdf_report_extraction_gap_with_original_retained(self):
        for raw,reason in ((pdf_bytes(blank=True),'pdf_no_extractable_text'),(pdf_bytes(encrypted=True),'pdf_encrypted')):
            with self.subTest(reason=reason):
                response=self.read(raw)
                self.assertEqual(response['status'],'unknown',response)
                self.assertEqual(response['data']['extracted_files'][0]['reason'],reason)
                self.assertEqual(response['data']['extracted_files'][0]['status'],'parse_failed')
                self.assertTrue(any(g['name'].startswith(reason) for g in response['data']['coverage']['items']))
                self.assertTrue(response['evidence'])

    def test_login_and_permission_remain_authorization_failures(self):
        for mode in ('login','forbidden','wrapper-login','wrapper-forbidden'):
            response=self.read(pdf_bytes(),mode=mode)
            self.assertEqual(response['status'],'unavailable',response)
            self.assertEqual(response['error']['code'],'needs_authorization',response)
            self.assertIn('login_redirect' if mode.endswith('login') else 'http_forbidden',response['error']['message'])
            self.assertIsNone(response['data'])

    def test_resource_text_through_real_core_socket_and_mcp(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.tools import mcp_server
        raw=pdf_bytes()
        env=dict(PATH=os.environ['PATH'],SYNTHETIC_AUTH_REF=str(self.auth),SYNTHETIC_EXPORT_DIR=self.config['staging_dir'],SYNTHETIC_PDF_B64=base64.b64encode(raw).decode())
        node=NodeGatewayClient(['node',str(ROOT/'attendance/moodle/gateway/tests/fixtures/resource_wire_cli.mjs')],env=env)
        # Short /tmp paths also fit Darwin's Unix socket pathname limit.
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            config=dict(self.config,core_socket=tmp+'/core.sock',core_host_socket=tmp+'/host.sock')
            factory=runtime_factory(config,environ=self.env,node=node)
            server=CoreServer(tmp+'/db',tmp+'/blobs',tmp+'/core.sock',moodle_gateway_factory=factory,moodle_gateway_owner_ref='synthetic-owner')
            server.start()
            try:
                dispatcher=mcp_server.CoreDispatcher(tmp+'/core.sock')
                for freshness in ('current','cached'):
                    reply=mcp_server.handle_message({'id':1,'method':'tools/call','params':{'name':'read_moodle','arguments':{'object_ref':REF,'freshness':freshness}}},dispatcher)
                    response=json.loads(reply['result']['content'][0]['text'])
                    self.assertEqual(response['status'],'ok',response)
                    self.assertIn('Synthetic report page two.',response['data']['text'])
                    self.assertTrue(response['evidence'][0]['blob_ref'].startswith('blob:'))
            finally:server.stop()

    def test_pdf_extraction_budget_and_integrity_fail_closed(self):
        from types import SimpleNamespace
        from adapters.moodle_gateway.pdf_text import extract_pdf
        from adapters.moodle_gateway.tests.fakes import evidence
        raw=pdf_bytes();sha=hashlib.sha256(raw).hexdigest();ev=evidence(sha,'blob:'+sha)
        core=SimpleNamespace(read_blob=lambda ref:raw)
        for limits in ({'max_chars':6},{'max_pages':1}):
            value=extract_pdf(core,ev,**limits)
            self.assertEqual(value['status'],'budget_exceeded')
            self.assertLessEqual(len(value['pages']),1)
        self.assertEqual(extract_pdf(SimpleNamespace(read_blob=lambda ref:raw+b'corrupt'),ev)['reason'],'pdf_original_integrity_failed')
        broken=b'%PDF-1.4\nmalformed';sha=hashlib.sha256(broken).hexdigest()
        self.assertEqual(extract_pdf(SimpleNamespace(read_blob=lambda ref:broken),evidence(sha,'blob:'+sha))['reason'],'pdf_parse_failed')

    def test_parser_timeout_returns_gap_and_next_read_recovers(self):
        from types import SimpleNamespace
        from adapters.moodle_gateway.pdf_text import extract_pdf
        from adapters.moodle_gateway.tests.fakes import evidence
        raw=pdf_bytes(texts=('A'*1000000,));self.assertLess(len(raw),3000)
        sha=hashlib.sha256(raw).hexdigest();ev=evidence(sha,'blob:'+sha)
        core=SimpleNamespace(read_blob=lambda ref:raw)
        timed=extract_pdf(core,ev,max_parser_seconds=0.001)
        self.assertEqual(timed['status'],'budget_exceeded')
        self.assertEqual(timed['reason'],'pdf_parse_budget_exceeded')
        bounded=extract_pdf(core,ev)
        self.assertEqual(bounded['status'],'budget_exceeded')
        self.assertEqual(len(bounded['pages'][0]['text']),60000)
        normal=pdf_bytes();sha=hashlib.sha256(normal).hexdigest()
        self.assertEqual(extract_pdf(SimpleNamespace(read_blob=lambda ref:normal),evidence(sha,'blob:'+sha))['status'],'fetched')
