import asyncio
import importlib.util
from pathlib import Path
import sys
import unittest
from adapters.secretary_school.tests import test_service
from adapters.secretary_school.mcp_server import Bridge

PLUGIN=Path(__file__).resolve().parents[3]/'deploy/hermes/plugins/school_ingress/__init__.py'
spec=importlib.util.spec_from_file_location('school_ingress',PLUGIN)
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)


class IngressTests(unittest.TestCase):
    setUp = test_service.ServiceTests.setUp
    call = test_service.ServiceTests.call
    def test_request_local_binding_cannot_use_previous_message(self):
        ingress=module.TrustedSchoolIngress(self.core,owner='owner',chat='private-chat')
        bridge=Bridge(self.service,enrollment_key=ingress.enrollment_key)
        event=module.GatewayEvent('owner','private-chat','secretary-school','new-event',
                                  '/school enroll 秘书工作','book')
        async def check():
            with ingress.turn(event):
                result=await bridge.call_tool('enroll_learning_book',{})
                self.assertEqual(result['status'],'ok')
                # A sibling task with ordinary chat must not reuse this turn's grant.
                ordinary=module.GatewayEvent('owner','private-chat','secretary-school','chat','hello','book')
                async def sibling():
                    with ingress.turn(ordinary):
                        self.assertEqual((await bridge.call_tool('enroll_learning_book',{}))['status'],'failed')
                await asyncio.create_task(sibling())
                self.assertEqual((await bridge.call_tool('enroll_learning_book',{}))['status'],'ok')
            self.assertEqual((await bridge.call_tool('enroll_learning_book',{}))['status'],'failed')
        asyncio.run(check())
        for field,value in [('sender','intruder'),('chat','other-chat'),('profile','frugal')]:
            params=dict(sender='owner',chat='private-chat',profile='secretary-school',event_id='bad',text='/school enroll yes',artifact_ref='book')
            params[field]=value
            with self.assertRaises(ValueError):
                with ingress.turn(module.GatewayEvent(**params)): pass

    def test_stdio_mcp_real_core_fake_runner_smoke(self):
        import io,json
        from adapters.secretary_school.mcp_server import serve
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        messages=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},
                  {'jsonrpc':'2.0','method':'notifications/initialized'},
                  {'jsonrpc':'2.0','id':2,'method':'tools/list'},
                  {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'study_book','arguments':{'enrollment_id':eid,'batch_limit':2}}},
                  {'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'get_learning_progress','arguments':{'enrollment_id':eid}}}]
        output=io.StringIO()
        asyncio.run(serve(self.bridge,io.StringIO(''.join(json.dumps(m)+'\n' for m in messages)),output))
        replies=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([r['id'] for r in replies],[1,2,3,4])
        self.assertEqual(len(replies[1]['result']['tools']),5)
        result=json.loads(replies[2]['result']['content'][0]['text'])
        self.assertEqual(result['data']['committed_units'],2)
        result=json.loads(replies[3]['result']['content'][0]['text'])
        self.assertEqual(len(result['data']['read_units']),2)

    def test_top_level_unknowns_survive_success_and_restart(self):
        original=self.runner.execute
        async def with_unknown(request):
            result=await original(request)
            result.payload['unknowns']=[]
            return result
        self.runner.execute=with_unknown
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        self.call('study_book',{'enrollment_id':eid,'batch_limit':2})
        from assisthub_core.learning.service import LearningService
        from adapters.secretary_school.service import SchoolService
        from assisthub_core.store import Store
        db, blobs = self.store.db_path, self.store.blob_dir
        self.store.close()
        self.store = Store(db, blobs)
        fresh=Bridge(SchoolService(LearningService(self.store,'owner'),self.runner))
        result=asyncio.run(fresh.call_tool('query_learned_material',{'query':'会议'}))
        self.assertIn('Not tested',result['data']['records'][0]['note']['unknowns'])


class ResearchToolTests(unittest.TestCase):
    def test_research_tools_pass_without_turn_credential(self):
        for tool in ('web_search', 'web_extract', 'mcp__scholar_raw__openalex_search', 'mcp__research_export__research_export'):
            self.assertIsNone(module.pre_tool_call(tool_name=tool, args={'query': 'x'}))

    def test_deep_research_turns_route_to_delegate(self):
        for text in ('帮我做一个平台劳动的文献综述', '我的研究设计有什么漏洞', 'Draft a literature review on gig work'):
            self.assertIn('delegate_task', module._research_route(text))
        for text in ('把这本书给你学：了解第三章', '今天学到哪了', '/school enroll 目标', '', None):
            self.assertIsNone(module._research_route(text))
        self.assertIn('delegate_task', module.pre_llm_call(user_message='开题报告怎么写')['context'])
        self.assertIn('delegate_task', module._research_route('你能调用opus了吗'))
        self.assertIn('Opus', module.pre_llm_call(user_message='今天学到哪了')['context'])
        self.assertIn('research_export', module.pre_llm_call(user_message='把结果导出发我')['context'])
        self.assertIsNone(module.pre_tool_call(tool_name='delegate_task', args={}))

    def test_other_tools_stay_blocked(self):
        for tool in ('terminal', 'browser_navigate', 'mcp__scholar_raw_evil', 'web_search_x'):
            self.assertEqual(module.pre_tool_call(tool_name=tool, args={})['action'], 'block')

if __name__=='__main__': unittest.main()
