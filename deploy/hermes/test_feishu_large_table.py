"""R4: full synthetic tables, native file port and bounded result cards."""
import csv
import io
import json
import unittest
from unittest.mock import patch

import feishu_evidence_views as views
import feishu_ui_delivery as ui
import test_feishu_ui_delivery as runtime
from deploy.hermes import u5_evidence_samples as samples
import test_u5_evidence_samples as u5_tests


def resolved(name='evidence_large'):
    result, pack = samples.build_sample(name)
    return dict(result=result.to_dict(), pack=pack.to_dict())


class CsvTests(unittest.TestCase):
    def test_bom_header_100_rows_and_complete_chinese_contents(self):
        artifact = views.evidence_table_csv(**resolved())
        self.assertTrue(artifact['content'].startswith(b'\xef\xbb\xbf'))
        rows = list(csv.reader(io.StringIO(artifact['content'].decode('utf-8-sig'))))
        self.assertEqual(rows[0], ['表', '行', '列1'])
        self.assertEqual(len(rows), 101)
        self.assertEqual(rows[1], ['1', '1', '合成表格行 1'])
        self.assertEqual(rows[-1], ['1', '100', '合成表格行 100'])
        self.assertEqual(artifact['row_count'], 100)
        self.assertEqual(artifact['media_type'], 'text/csv')

    def test_small_table_and_small_evidence_do_not_create_files(self):
        data = resolved()
        data['pack']['items'] = data['pack']['items'][:2]
        self.assertIsNone(views.evidence_table_csv(**data))
        self.assertIsNone(views.evidence_table_csv(**resolved('evidence_ok')))

    def test_multiple_columns_csv_quotes_newlines_and_unknown_cells(self):
        data = resolved()
        item = json.loads(json.dumps(data['pack']['items'][0]))
        item.update(evidence_id='second-cell', excerpt='中文,引号"\n第二行')
        item['locator']['column'] = 2
        data['pack']['items'].append(item)
        data['pack']['items'][1]['excerpt'] = None
        artifact = views.evidence_table_csv(**data)
        rows = list(csv.reader(io.StringIO(artifact['content'].decode('utf-8-sig'))))
        self.assertEqual(rows[0], ['表', '行', '列1', '列2'])
        self.assertEqual(rows[1][-1], item['excerpt'])
        self.assertEqual(rows[2][2:], ['未知', '未知'])
        self.assertEqual(artifact['row_count'], 100)

    def test_duplicate_cell_is_refused_rather_than_silently_dropped(self):
        data = resolved()
        data['pack']['items'][1]['locator'] = data['pack']['items'][0]['locator']
        with self.assertRaises(ValueError): views.evidence_table_csv(**data)

    def test_csv_preserves_long_excerpt_and_neutralizes_formula_and_private_refs(self):
        data=resolved();data['pack']['items'][0]['excerpt']='原'*1000
        data['pack']['items'][1]['excerpt']='=1+1'
        data['pack']['items'][2]['excerpt']=data['pack']['items'][2]['material_ref']['blob_ref']
        artifact=views.evidence_table_csv(**data)
        rows=list(csv.reader(io.StringIO(artifact['content'].decode('utf-8-sig'))))
        self.assertEqual(rows[1][2],'原'*1000)
        self.assertEqual(rows[2][2],"'=1+1")
        self.assertEqual(rows[3][2],'私有引用已隐藏')

    def test_file_note_is_bottom_group_bounded_and_does_not_hide_gaps(self):
        data = resolved()
        data['result']['status'] = 'partial'
        data['result']['gaps'] = [{'code':'fetch_failed','detail':'合成缺口'}]
        for status, note in [('delivered','全表已作为文件发送'), ('unknown','全表交付状态未知')]:
            payload = views.build_evidence_view('evidence', **data,
                file_delivery=dict(name='evidence-full-table.csv', row_count=100, status=status))
            self.assertIn(note, json.dumps(payload['groups'][-1], ensure_ascii=False))
            self.assertIn('100 行', json.dumps(payload, ensure_ascii=False))
            self.assertIn('读取失败', json.dumps(payload, ensure_ascii=False))
            self.assertNotIn('合成表格行 100', json.dumps(payload, ensure_ascii=False))
            card = samples.render_result(samples.validate_result(payload))
            samples.validate_card(card)


class NativeTableTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = runtime.RuntimeTests.asyncSetUp
    bind = runtime.RuntimeTests.bind

    def stage(self, b, data=None):
        return ui.stage_agent_evidence(b, dict(messages=[dict(role='tool',
            content=json.dumps((data or resolved())['pack']))]))

    async def test_native_upload_uses_existing_sdk_helpers(self):
        b = self.bind(); calls = []
        self.adapter._client = self.NS(im=self.NS(v1=self.NS(file=self.NS(create='native-upload'))))
        self.adapter._build_file_upload_body = lambda **kw: kw
        self.adapter._build_file_upload_request = lambda body: body
        self.adapter._response_succeeded = lambda response: response.success
        self.adapter._extract_response_field = lambda response, key: getattr(response, key, None)
        async def blocking(method, request):
            calls.append((method, request['file_type'], request['file_name'], request['file'].read()))
            return self.NS(success=True, file_key='synthetic-file')
        self.adapter._run_blocking = blocking
        artifact = views.evidence_table_csv(**resolved())
        self.assertEqual(await ui.native_upload_evidence_csv(b, artifact), 'synthetic-file')
        self.assertEqual(calls, [('native-upload', 'stream', artifact['name'], artifact['content'])])

    async def test_native_file_send_uses_trusted_reply_root_thread_and_uuid(self):
        b=self.bind();calls=[]
        self.adapter._client=self.NS(im=self.NS(v1=self.NS(file=self.NS(create='upload'),
            message=self.NS(reply='reply',create='create'))))
        self.adapter._build_file_upload_body=lambda **kw:kw
        self.adapter._build_file_upload_request=lambda body:body
        self.adapter._build_reply_message_body=lambda **kw:kw
        self.adapter._build_reply_message_request=lambda mid,body:dict(root=mid,body=body)
        self.adapter._response_succeeded=lambda response:response.success
        self.adapter._extract_response_field=lambda response,key:getattr(response,key,None)
        async def blocking(method,request):
            if method=='upload':
                calls.append((method,request['file'].read()))
                return self.NS(success=True,file_key='key')
            calls.append((method,request))
            return self.NS(success=True,message_id='file-mid')
        self.adapter._run_blocking=blocking
        artifact=views.evidence_table_csv(**resolved())
        receipt=await ui.deliver_evidence_file(b,artifact)
        self.assertEqual(receipt['status'],'delivered')
        self.assertEqual(calls[1][0],'reply')
        self.assertEqual(calls[1][1]['root'],b.turn.root_message_id)
        body=calls[1][1]['body']
        self.assertTrue(body['reply_in_thread'])
        self.assertEqual(body['msg_type'],'file')
        self.assertEqual(json.loads(body['content']),{'file_key':'key'})
        self.assertEqual(body['uuid_value'],receipt['uuid'])

    async def test_missing_upload_key_never_sends_a_file_or_claims_success(self):
        b=self.bind();self.stage(b);sent=[]
        async def upload(*args):return None
        async def send(bound,kind,payload,*args):
            sent.append((kind,payload));return dict(status='delivered',message_id='card')
        with patch.object(ui,'native_upload_evidence_csv',upload),patch.object(ui,'native_send',send):
            await ui.final_card(b,'')
        self.assertEqual([kind for kind,_ in sent],['interactive'])
        self.assertIn('全表交付状态未知',sent[0][1])

    async def test_large_staged_tool_sends_file_then_bounded_card_once(self):
        b = self.bind(); sent = []; uploaded = []
        self.assertTrue(self.stage(b))
        async def upload(bound, artifact):
            self.assertIs(bound, b); uploaded.append(artifact); return 'synthetic-file'
        async def send(bound, kind, payload, uuid, quote):
            self.assertIs(bound, b); sent.append((kind, json.loads(payload), quote))
            return dict(status='delivered', message_id='synthetic-'+kind)
        with patch.object(ui,'native_upload_evidence_csv',upload), patch.object(ui,'native_send',send):
            self.assertEqual((await ui.final_card(b,'模型尾部'))['status'], 'delivered')
            await ui.final_card(b,'模型尾部')
        self.assertEqual([s[0] for s in sent], ['file','interactive'])
        self.assertEqual(sent[0][1], {'file_key':'synthetic-file'})
        self.assertTrue(sent[0][2])
        self.assertEqual(len(uploaded), 1)
        text = json.dumps(sent[1][1], ensure_ascii=False)
        self.assertIn('全表已作为文件发送', text)
        self.assertIn('100 行', text)
        self.assertNotIn('合成表格行 100', text)

    async def test_upload_failure_or_missing_confirmation_keeps_unknown(self):
        for fail in ('upload', 'send'):
            b = self.bind(); ui._memory(b)['finished'] = False
            # Each attempt uses an independent trusted turn and journal.
            from dataclasses import replace
            b = replace(b, turn=replace(b.turn, turn=fail))
            self.stage(b); sent = []
            async def upload(*args):
                if fail == 'upload': raise TimeoutError('synthetic')
                return 'synthetic-file'
            async def send(bound, kind, payload, *args):
                sent.append((kind, payload))
                return dict(status='unknown') if kind=='file' else dict(status='delivered',message_id='card')
            with patch.object(ui,'native_upload_evidence_csv',upload), patch.object(ui,'native_send',send):
                await ui.final_card(b,'')
            text = next(payload for kind,payload in sent if kind=='interactive')
            self.assertIn('全表交付状态未知', text)
            self.assertNotIn('全表已作为文件发送', text)

    async def test_unknown_file_delivery_never_uploads_or_sends_twice(self):
        b=self.bind(); artifact=views.evidence_table_csv(**resolved()); calls=[]
        async def upload(*args): calls.append('upload'); return 'synthetic-file'
        async def send(*args): calls.append('send'); return dict(status='unknown',message_id='file-mid')
        async def read(*args): calls.append('read'); return None
        with patch.object(ui,'native_upload_evidence_csv',upload), patch.object(ui,'native_send',send), patch.object(ui,'native_evidence_file_readback',read):
            self.assertEqual((await ui.deliver_evidence_file(b, artifact))['status'],'unknown')
            self.assertEqual((await ui.deliver_evidence_file(b, artifact))['status'],'unknown')
        self.assertEqual(calls, ['upload','send','read','read'])

    async def test_existing_document_is_preferred_and_small_table_never_uploads(self):
        for name in ('evidence_large','evidence_ok'):
            from dataclasses import replace
            b=replace(self.bind(),turn=replace(self.bind().turn,turn=name))
            token=ui.EVIDENCE_DOCUMENT.set(lambda data:'https://example.org/existing')
            try:self.stage(b,resolved(name))
            finally:ui.EVIDENCE_DOCUMENT.reset(token)
            async def send(*args):return dict(status='delivered',message_id='card')
            with patch.object(ui,'native_upload_evidence_csv',side_effect=AssertionError('unnecessary file')), patch.object(ui,'native_send',send):
                await ui.final_card(b,'')
            if name=='evidence_large':self.assertIn('https://example.org/existing', ui.semantic_plain(ui._memory(b)['view']))

    async def test_present_evidence_uses_existing_document_hook(self):
        b=self.bind();calls=[]
        token=ui.CURRENT.set(b);resolver=ui.EVIDENCE_RESOLVER.set(lambda ref:resolved())
        publisher=ui.EVIDENCE_DOCUMENT.set(lambda data:calls.append(data) or 'https://example.org/existing')
        try:
            self.assertEqual(json.loads(ui.present_evidence({'result_ref':'synthetic','view':'evidence'})),{'status':'staged'})
            self.assertIn('https://example.org/existing',ui.semantic_plain(ui._memory(b)['view']))
        finally:ui.EVIDENCE_DOCUMENT.reset(publisher);ui.EVIDENCE_RESOLVER.reset(resolver);ui.CURRENT.reset(token)
        self.assertEqual(len(calls),1)

    async def test_replaced_result_does_not_send_a_stale_table(self):
        b=self.bind();self.stage(b)
        token=ui.CURRENT.set(b)
        try:
            response=ui.present_result(dict(conclusion='合成新结果',groups=[dict(id='new',rows=[dict(id=str(i),title='新项目',status_class='info',status_text='未知') for i in range(3)])]))
            self.assertEqual(json.loads(response),{'status':'staged'})
        finally:ui.CURRENT.reset(token)
        async def send(*args):return dict(status='delivered',message_id='card')
        with patch.object(ui,'native_upload_evidence_csv',side_effect=AssertionError('stale table')),patch.object(ui,'native_send',send):
            await ui.final_card(b,'')
        self.assertNotIn('全表',ui.semantic_plain(ui._memory(b)['view']))

    async def test_oversized_export_shows_unknown_without_attempting_upload(self):
        b=self.bind();data=resolved()
        for item in data['pack']['items']:item['excerpt']='原'*20000
        self.stage(b,data)
        async def send(*args):return dict(status='delivered',message_id='card')
        with patch.object(ui,'native_upload_evidence_csv',side_effect=AssertionError('oversized table')),patch.object(ui,'native_send',send):
            await ui.final_card(b,'')
        self.assertIn('全表交付状态未知',ui.semantic_plain(ui._memory(b)['view']))

    async def test_file_readback_checks_chat_thread_type_key_and_deletion(self):
        import sys
        from types import ModuleType
        b=self.bind()
        sdk=ModuleType('lark_oapi.api.im.v1')
        class Request:
            @classmethod
            def builder(cls):return cls()
            def message_id(self,mid):self.mid=mid;return self
            def build(self):return self
        sdk.GetMessageRequest=Request
        self.adapter._client=self.NS(im=self.NS(v1=self.NS(message=self.NS(get='get-file'))))
        self.adapter._response_succeeded=lambda r:True
        item=self.NS(message_id='mid',chat_id='chat',thread_id='thread',msg_type='file',deleted=False,
                     body=self.NS(content=json.dumps({'file_key':'key'})))
        async def blocking(method,request):
            self.assertEqual(method,'get-file');self.assertEqual(request.mid,'mid')
            return self.NS(data=self.NS(items=[item]))
        self.adapter._run_blocking=blocking
        receipt=dict(message_id='mid',file_key='key')
        with patch.dict(sys.modules,{'lark_oapi.api.im.v1':sdk}):
            self.assertEqual(await ui.native_evidence_file_readback(b,receipt),dict(status='delivered',message_id='mid'))
            for field,value in [('message_id','other'),('chat_id','other'),('thread_id','other'),('msg_type','text'),('deleted',True)]:
                old=getattr(item,field);setattr(item,field,value)
                self.assertIsNone(await ui.native_evidence_file_readback(b,receipt))
                setattr(item,field,old)
            item.body.content=json.dumps({'file_key':'other'})
            self.assertIsNone(await ui.native_evidence_file_readback(b,receipt))


class LargeSampleTests(unittest.TestCase):
    setUp = u5_tests.SenderTests.setUp
    run_cli = u5_tests.SenderTests.run_cli
    def test_large_sample_sends_csv_to_same_group_before_card(self):
        code,out,_=self.run_cli(['evidence_large'])
        self.assertEqual(code,0)
        content,mime,name=self.fake.upload
        self.assertEqual(mime,'text/csv'); self.assertTrue(name.endswith('.csv'))
        self.assertEqual(len(list(csv.reader(io.StringIO(content.decode('utf-8-sig'))))),101)
        sends=self.fake.sends()
        self.assertEqual([c[2]['msg_type'] for c in sends],['file','interactive'])
        from test_u5_evidence_samples import CHAT
        self.assertTrue(all(c[2]['receive_id']==CHAT for c in sends))
        self.assertIn('全表已作为文件发送',sends[-1][2]['content'])
        self.assertIn('evidence_large delivered',out)

    def test_large_sample_upload_failure_still_shows_unknown_card(self):
        original=self.fake.request
        def request(method,path,**kwargs):
            if path=='/im/v1/files':raise TimeoutError('synthetic')
            return original(method,path,**kwargs)
        self.fake.request=request
        code,_,_=self.run_cli(['evidence_large'])
        self.assertNotEqual(code,0)
        self.assertEqual(len(self.fake.sends()),1)
        self.assertIn('全表交付状态未知', self.fake.sends()[0][2]['content'])

    def test_large_sample_recovery_does_not_resend_file_or_change_initial_note(self):
        self.fake.readback='unknown'
        self.assertNotEqual(self.run_cli(['evidence_large'])[0],0)
        before=len(self.fake.calls);self.fake.readback='delivered'
        self.assertNotEqual(self.run_cli(['evidence_large'])[0],0)
        self.assertEqual(len(self.fake.sends()),2)
        self.assertFalse(any(c[0]=='POST' and c[1]=='/im/v1/files' for c in self.fake.calls[before:]))
