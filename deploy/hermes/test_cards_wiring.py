"""CARDS: synthetic tool outputs through the final delivery boundary."""
import json
import unittest
from unittest.mock import patch
import test_feishu_ui_delivery as runtime
from test_feishu_evidence_views import fixture
from adapters.capability_contracts import CapabilityResult, EvidencePack
from adapters.moodle_gateway.tests.fakes import result as gateway_result, evidence
import feishu_evidence_views as views


class CardsWiringTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = runtime.RuntimeTests.asyncSetUp
    bind = runtime.RuntimeTests.bind

    async def test_tool_transcript_stages_evidence_and_final_sends_card(self):
        b = self.bind(); result, pack, _ = fixture()
        result['data']['evidence_pack'] = pack
        sent = []
        async def send(kind, payload, *args):
            sent.append((kind, json.loads(payload))); return dict(status='delivered', message_id='synthetic')
        async def read(*args): return None
        async def update(*args): return True
        agent = dict(messages=[dict(role='user', content='合成查询'),
            dict(role='tool', content=json.dumps(result))])
        self.assertTrue(self.ui.stage_agent_evidence(b, agent))
        with runtime.patch_runtime_transport(self.ui, send, read, update):
            receipt = await self.ui.final_card(b, '模型尾部')
        self.assertEqual(receipt['status'], 'delivered')
        self.assertEqual(sent[0][0], 'interactive')
        text = json.dumps(sent[0][1], ensure_ascii=False)
        self.assertIn('检索时间', text); self.assertIn('来源', text)
        self.assertNotIn('模型尾部', text)

    async def test_installed_turn_wrapper_consumes_tool_output_without_model_present(self):
        b=self.bind();result,pack,_=fixture();result['data']['evidence_pack']=pack
        output=dict(messages=[dict(role='user',content='合成'),dict(role='tool',content=json.dumps(result))])
        class Turns:
            def _delivery_adapter_for(inner,source):return self.adapter
            async def _hmwa_prepare_turn(inner,*args):return None,[]
            async def _run_agent(inner,message,context_prompt,history,source,session_id,**kw):return output
            def _run_agent_display_settings(inner,source):pass
            def _proxy_stream_consumer(inner,*args):pass
            async def _run_agent_inactivity_warning(inner,*args):pass
            async def _run_agent_notify_long_running(inner,*args):pass
            def _hmwa_prepend_reasoning(inner,*args):pass
            def _hmwa_runtime_footer_line(inner,*args):pass
        self.ui.install_turn(Turns)
        with patch.object(self.ui,'bind_turn',return_value=b):
            self.assertIs(await Turns()._run_agent('合成','',[],self.source,'sid'),output)
        self.assertIsNotNone(self.ui._memory(b)['view'])
        self.assertIsNone(self.ui.CURRENT.get())

    async def test_historical_tool_and_model_claim_are_not_evidence(self):
        b = self.bind(); result, _, _ = fixture()
        for agent in (dict(messages=[dict(role='tool',content=json.dumps(result)), dict(role='user',content='new')]),
                      dict(messages=[dict(role='assistant',content=json.dumps(result))])):
            self.assertFalse(self.ui.stage_agent_evidence(b,agent))
        self.assertIsNone(self.ui._memory(b)['view'])

    async def test_very_large_table_calls_bound_document_path_and_keeps_gap(self):
        b=self.bind(); result,pack,_=fixture(100,coverage='partial',missing=({'code':'fetch_failed'},))
        pack['items'][0]['locator']={'kind':'table_cell','table':1,'row':1,'column':1}
        calls=[]
        def document(resolved):
            calls.append(resolved);return 'https://example.org/synthetic-details'
        with patch.object(self.ui,'EVIDENCE_DOCUMENT',create=True) as context:
            context.get.return_value=document
            self.assertTrue(self.ui.stage_agent_evidence(b,dict(messages=[dict(role='tool',content=json.dumps(pack))])))
        self.assertEqual(len(calls),1)
        text=self.ui.semantic_plain(self.ui._memory(b)['view'])
        self.assertIn('读取失败',text);self.assertIn('https://example.org/synthetic-details',text)
        self.assertLess(len(text),4000)
        self.assertIn('检索时间',text);self.assertIn('来源',text)

    async def test_unknown_is_not_complete_and_failed_document_is_uncovered(self):
        b=self.bind(); _,pack,_=fixture(100,coverage='unknown')
        self.assertTrue(self.ui.stage_agent_evidence(b,dict(messages=[dict(role='tool',content=json.dumps(pack))])))
        self.assertNotIn('已齐',self.ui.semantic_plain(self.ui._memory(b)['view']))
        self.assertEqual(self.ui._memory(b)['uncovered'],'large_table_requires_document_or_attachment')

    def test_gateway_public_id_link_and_capability_item_references(self):
        gateway=gateway_result({'text':'合成'});gateway['evidence']=[evidence('a'*64)]
        resolved=views.resolve_evidence_result(gateway)
        text=json.dumps(views.build_evidence_view('evidence',**resolved),ensure_ascii=False)
        self.assertIn('https://example.invalid/mod/assign/view.php?id=2001',text)
        result,pack,_=fixture()
        result['evidence_refs']=pack['items']
        resolved=views.resolve_evidence_result(result)
        text=json.dumps(views.build_evidence_view('evidence',**resolved),ensure_ascii=False)
        self.assertIn('检索时间：2026-10-03T10:00:00Z',text)

    def test_visual_result_items_and_tables_use_document_path(self):
        result,pack,_=fixture(40,coverage='partial')
        pack['items'][0]['locator']={'kind':'table_cell','table':1,'row':1,'column':1}
        result['data']={'items':pack['items'],'tables':[{'table':1,'rows':40,'columns':1}], 'complete':False}
        result['evidence_refs']=[item['evidence_id'] for item in pack['items']]
        resolved=views.resolve_evidence_result(result)
        self.assertEqual(len(resolved['pack']['items']),40)
        payload=views.build_evidence_view('evidence',**resolved)
        self.assertIn('large_table_requires_document_or_attachment',json.dumps(payload))
        self.assertNotIn('已齐',payload['conclusion'])

    def test_types_gateway_original_links_and_full_emoji_filter(self):
        result,pack,_=fixture()
        item=pack['items'][0];item['excerpt']='合成 ✓ ☀ © ❤️ 1️⃣ 😀';item['material_ref']['source_ref']['url']='https://example.org/original'
        for value in (EvidencePack.from_dict(pack), CapabilityResult.from_dict(result),pack,result):
            resolved=views.resolve_evidence_result(value)
            payload=views.build_evidence_view('evidence',**resolved)
            self.assertNotIn('☀',json.dumps(payload,ensure_ascii=False))
        resolved=views.resolve_evidence_result(pack)
        text=json.dumps(views.build_evidence_view('evidence',**resolved),ensure_ascii=False)
        self.assertIn('https://example.org/original',text)
        gateway=gateway_result({'text':'合成'});gateway['evidence']=[evidence('a'*64)]
        resolved=views.resolve_evidence_result(gateway)
        text=json.dumps(views.build_evidence_view('evidence',**resolved),ensure_ascii=False)
        self.assertIn('检索时间：未知',text);self.assertNotIn('已齐',text)
