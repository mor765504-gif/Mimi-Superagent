import importlib.util
import json
import subprocess
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
BASE="fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b"

class Profile(unittest.TestCase):
    def test_old_persona_profiles_unchanged(self):
        old=json.loads(subprocess.check_output(['git','show',f'{BASE}:deploy/hermes/persona/profiles.json'],cwd=ROOT));new=json.loads((ROOT/'deploy/hermes/persona/profiles.json').read_text())
        for key,value in old['profiles'].items():self.assertEqual(new['profiles'][key],value)
        self.assertEqual(new['profiles']['frugal']['character_id'],'mimi');self.assertFalse(new['profiles']['frugal']['planner_enabled'])
        before=json.loads(subprocess.check_output(['git','show',f'{BASE}:deploy/hermes/persona/card.json'],cwd=ROOT));after=json.loads((ROOT/'deploy/hermes/persona/card.json').read_text())
        entries=after['data']['character_book']['entries'];after['data']['character_book']['entries']=[e for e in entries if not str(e['id']).startswith('frugal-')]
        for example in after['data']['extensions']['assisthub']['examples']:
            if example['id'] in ['soul-v2-ex%02d'%i for i in range(1,9)]:
                self.assertEqual(example['profiles'],['default','maint','link-intake','frugal'])
                example['profiles'].remove('frugal')
        self.assertEqual(before,after)
    def test_missing_secret_does_not_enable_gateway(self):
        env=(ROOT/'deploy/hermes/frugal/.env.example').read_text();self.assertNotIn('=true',env.lower())
        config=(ROOT/'deploy/hermes/frugal/config.sample.yaml').read_text();self.assertIn('mimi_tavern',config)
        self.assertNotIn('mcp-assisthub-core',config);self.assertIn('mcp-flight-compare, clarify',config)
    def test_hook_dynamic_message_id_and_scope(self):
        spec=importlib.util.spec_from_file_location('frugal_ingress',ROOT/'deploy/hermes/plugins/frugal_ingress/__init__.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        current={'HERMES_SESSION_PROFILE':'frugal','HERMES_SESSION_USER_ID':'u','HERMES_SESSION_CHAT_ID':'chat','HERMES_SESSION_MESSAGE_ID':'m1','HERMES_SESSION_PLATFORM':'feishu'}
        module.session_value=lambda k:current.get(k,'')
        class Client:
            def travel(self,op,a):return {'request_key':a['message_id'],'message_id':a['message_id']}
        module.client=lambda:Client()
        # Runtime alias lookup is imported lazily; this offline fixture supplies
        # an empty binding instead of depending on an installed Hermes package.
        scope = SimpleNamespace(current_secret_scope=lambda: {})
        with patch.dict('sys.modules', {'agent.secret_scope': scope}):
            a=module.pre_tool_call(tool_name='mcp_flight_compare_compare_flights',args={'query':{},'request_key':'fake'})
        self.assertEqual(a['args']['request_key'],'m1');current['HERMES_SESSION_MESSAGE_ID']='m2'
        with patch.dict('sys.modules', {'agent.secret_scope': scope}):
            self.assertEqual(module.pre_tool_call(tool_name='mcp_flight_compare_compare_flights',args={'query':{}})['args']['request_key'],'m2')
        current['HERMES_SESSION_PROFILE']='default';self.assertIsNone(module.pre_tool_call(tool_name='mcp_flight_compare_compare_flights',args={}))

    def test_discovery_stays_unregistered_and_blocked(self):
        spec=importlib.util.spec_from_file_location('frugal_disabled',ROOT/'deploy/hermes/plugins/frugal_ingress/__init__.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        module.session_value=lambda k:'frugal'
        self.assertNotIn('find_travel_promotions', module.TOOLS)
        self.assertIn('import_travel_offer', module.TOOLS)
        for name in ('find_travel_promotions', 'mcp_flight_compare_find_travel_promotions'):
            self.assertEqual(module.pre_tool_call(tool_name=name,args={})['action'], 'block')


class PersonaBuild(unittest.TestCase):
    def test_actual_four_profile_build_and_legacy_behavior(self):
        import tempfile,sys
        with tempfile.TemporaryDirectory(prefix='frugal-build-') as td:
            td=Path(td);src=td/'base';src.mkdir()
            for name in ('card.json','profiles.json','runtime.yaml'):
                (src/name).write_bytes(subprocess.check_output(['git','show',f'{BASE}:deploy/hermes/persona/{name}'],cwd=ROOT))
            build=ROOT/'deploy/hermes/persona/build.py'
            for source,out,profiles in ((src,td/'old',['default','maint','link-intake']),(ROOT/'deploy/hermes/persona',td/'new',['default','maint','link-intake','frugal'])):
                subprocess.run([sys.executable,str(build),'build','--source',str(source),'--profiles',*profiles,'--output',str(out)],check=True,capture_output=True)
            for profile in ('default','maint','link-intake'):
                self.assertEqual((td/'old'/profile/'SOUL.md').read_text(),(td/'new'/profile/'SOUL.md').read_text())
                old=json.loads((td/'old'/profile/'bundle.json').read_text());new=json.loads((td/'new'/profile/'bundle.json').read_text())
                for key in ('overlay','runtime','examples_header'):self.assertEqual(old[key],new[key])
                # Exercise selection/compiler behavior, not only bundle metadata.
                for text in ('在吗','好烦啊睡不着','去查一下今天任务','帮我收一下这个链接'):
                    fixture=td/'turn.json';fixture.write_text(json.dumps({'clock':'2026-09-27T20:00:00+08:00','messages':[{'role':'system','content':'SOUL'},{'role':'user','content':text}]}))
                    outputs=[]
                    for variant in ('old','new'):
                        output=subprocess.check_output([sys.executable,str(build),'inspect','--bundle',str(td/variant/profile/'bundle.json'),'--fixture',str(fixture)])
                        outputs.append(json.loads(output)['messages'])
                    self.assertEqual(*outputs)
            frugal=json.loads((td/'new/frugal/bundle.json').read_text());self.assertEqual(frugal['overlay']['mode_id'],'frugal')
