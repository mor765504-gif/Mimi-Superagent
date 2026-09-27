"""Runs only under the installed Hermes interpreter; no credentials or sends."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient
from assisthub_core.travel.service import TravelService
from core.tests.test_travel_contracts import query,offer,NOW

ROOT=Path(__file__).resolve().parents[3]
try:
    from gateway.session_context import set_session_vars,clear_session_vars
    HERMES=True
except ImportError:HERMES=False

@unittest.skipUnless(HERMES,'run with installed Hermes PYTHONPATH for native boundary acceptance')
class HermesBoundary(unittest.TestCase):
    def test_native_feishu_event_context_hook_core(self):
        from plugins.platforms.feishu.adapter import FeishuAdapter
        from hermes_cli.plugins import PluginManager
        manager=PluginManager()
        module_path=ROOT/'deploy/hermes/plugins/frugal_ingress/__init__.py'
        spec=importlib.util.spec_from_file_location('frugal_live_plugin',module_path);plugin=importlib.util.module_from_spec(spec);spec.loader.exec_module(plugin)
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as server:
                server.travel_service=TravelService(server.store,'u','chat',clock=lambda:NOW,allow_synthetic=True);client=CoreClient(p/'sock');plugin.client=lambda:client
                snapshot=client.travel('start_comparison',{'query':query(),'request_key':'native'})
                lease=client.travel('lease_job',snapshot);receipt=client.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                client.travel('finish_job',dict(lease,expected_revision=receipt['revision']));snapshot=client.travel('read_comparison',snapshot)
                actions=client.travel('create_actions',snapshot);ref=next(iter(actions.values()))[0]['action_ref']
                adapter=object.__new__(FeishuAdapter);adapter._is_card_action_duplicate=lambda token:False
                adapter._dispatch_synthetic_event=AsyncMock()
                event=SimpleNamespace(event=SimpleNamespace(token='sdk-action-id',context=SimpleNamespace(open_chat_id='chat'),operator=SimpleNamespace(open_id='u'),action=SimpleNamespace(tag='button',value={'frugal_action_ref':ref})))
                asyncio.run(adapter._handle_card_action_event(event))
                actual=adapter._dispatch_synthetic_event.call_args.kwargs
                self.assertTrue(actual['text'].startswith('/card button '));self.assertEqual(actual['message_id'],'sdk-action-id')
                tokens=set_session_vars(platform='feishu',chat_id='chat',user_id='u',message_id=actual['message_id'],profile='frugal')
                try:
                    manager._hooks={'pre_llm_call':[plugin.pre_llm_call],'pre_tool_call':[plugin.pre_tool_call]}
                    result=manager.invoke_hook('pre_llm_call',user_message=actual['text'])[0];self.assertIn('已由Core核对',result['context'])
                    action=json.loads(result['context'].split('：',1)[1])
                    # A malicious change must be rejected across DIFFERENT callback worker threads.
                    bad=manager.invoke_hook('pre_tool_call',tool_name='mcp_flight_compare_verify_flight_offer',args=dict(action['arguments'],expected_offer_version=999))[0]
                    self.assertEqual(bad['action'],'block')
                    hook=manager.invoke_hook('pre_tool_call',tool_name='mcp_flight_compare_verify_flight_offer',args=action['arguments'])[0]
                    self.assertEqual(hook['action'],'modify')
                    self.assertTrue(client.travel('authorize_tool',{'tool':'verify_flight_offer','arguments':hook['args']})['authorized'])
                finally:clear_session_vars(tokens)

    def test_native_forwarded_import_preserves_material_kind(self):
        from hermes_cli.plugins import PluginManager
        from adapters.flight_compare.mcp_server import FlightTools
        manager=PluginManager()
        spec=importlib.util.spec_from_file_location('frugal_forwarded_plugin',ROOT/'deploy/hermes/plugins/frugal_ingress/__init__.py')
        plugin=importlib.util.module_from_spec(spec);spec.loader.exec_module(plugin)
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as server:
                server.travel_service=TravelService(server.store,'u','chat',clock=lambda:NOW)
                client=CoreClient(p/'sock');plugin.client=lambda:client
                manager._hooks={'pre_llm_call':[plugin.pre_llm_call],'pre_tool_call':[plugin.pre_tool_call]}
                tokens=set_session_vars(platform='feishu',chat_id='chat',user_id='u',message_id='forwarded-event',profile='frugal')
                try:
                    body='转发优惠：满1000减80，有效期至2026-12-31，名额需确认'
                    manager.invoke_hook('pre_llm_call',user_message=body)
                    who={'sender_id':'u','chat_id':'chat','message_id':'forwarded-event'}
                    original=client.travel('read_turn',who)['material_ref']
                    args={'material_type':'forwarded_message','material_ref':'untrusted-model-handle','request_key':'untrusted-model-key'}
                    hook=manager.invoke_hook('pre_tool_call',tool_name='mcp_flight_compare_import_travel_offer',args=args)[0]
                    self.assertEqual(hook['action'],'modify')
                    tools=FlightTools(client,providers={},run_workers=False)
                    result=tools.call('import_travel_offer',hook['args'])
                    self.assertEqual(result['status'],'ok',result)
                    self.assertTrue(result['data']['stored']);self.assertFalse(result['data']['applied'])
                    self.assertNotEqual(original,hook['args']['material_ref'])
                    self.assertEqual(client.travel('resolve_material',{'material_ref':original})['kind'],'text')
                    typed=client.travel('resolve_material',{'material_ref':hook['args']['material_ref']})
                    self.assertEqual(typed['kind'],'forwarded_message');self.assertEqual(typed['content'],body)
                    retry=manager.invoke_hook('pre_tool_call',tool_name='mcp_flight_compare_import_travel_offer',args=args)[0]
                    self.assertEqual(retry['args'],hook['args'])
                    self.assertEqual(tools.call('import_travel_offer',retry['args'])['data'],result['data'])
                    rows=server.store.conn.execute('SELECT kind,blob_sha FROM travel_materials ORDER BY kind').fetchall()
                    self.assertEqual([r['kind'] for r in rows],['forwarded_message','text'])
                    self.assertEqual(rows[0]['blob_sha'],rows[1]['blob_sha'])
                finally:clear_session_vars(tokens)
