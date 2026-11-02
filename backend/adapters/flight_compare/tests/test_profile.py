import importlib.util
import copy
import json
import subprocess
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
BASE="fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b"
FRUGAL_ENTRIES = {'frugal-mode', 'frugal-price-example', 'frugal-choice-example'}

class Profile(unittest.TestCase):
    def test_legacy_profile_overlays_and_frugal_entry_scope(self):
        old=json.loads(subprocess.check_output(['git','show',f'{BASE}:deploy/hermes/persona/profiles.json'],cwd=ROOT));new=json.loads((ROOT/'deploy/hermes/persona/profiles.json').read_text())
        for key,value in old['profiles'].items():self.assertEqual(new['profiles'][key],value)
        self.assertEqual(new['profiles']['frugal']['character_id'],'mimi');self.assertFalse(new['profiles']['frugal']['planner_enabled'])
        # This is a frugal isolation contract, not a freeze of the shared persona.
        # The Mimi/team persona changes (77f879ad..0ba47fe5) are independent of it.
        card=json.loads((ROOT/'deploy/hermes/persona/card.json').read_text())
        entries={e['id']:e for e in card['data']['character_book']['entries']}
        self.assertEqual({key for key in entries if str(key).startswith('frugal-')},FRUGAL_ENTRIES)
        self.assertEqual(set(new['profiles']['frugal']['include_entry_ids']),
                         set(new['profiles']['default']['include_entry_ids']) | FRUGAL_ENTRIES)
        for entry_id in FRUGAL_ENTRIES:
            self.assertEqual(entries[entry_id]['extensions']['assisthub']['profiles'],['frugal'])
        for profile,overlay in new['profiles'].items():
            if profile != 'frugal':
                self.assertTrue(FRUGAL_ENTRIES.isdisjoint(overlay['include_entry_ids']),profile)
        for example in card['data']['extensions']['assisthub']['examples']:
            if example['id'] in ['soul-v2-ex%02d'%i for i in range(1,9)]:
                self.assertEqual(example['profiles'],['default','maint','link-intake','frugal'])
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
    def test_frugal_build_preserves_other_profile_behavior(self):
        import tempfile,sys
        with tempfile.TemporaryDirectory(prefix='frugal-build-') as td:
            td=Path(td);src=td/'base';src.mkdir()
            # Hold the current shared persona constant on both sides. Remove only
            # the frugal overlay/entries and its shared-example membership in the
            # control source; later approved persona edits must reach every window.
            source=ROOT/'deploy/hermes/persona'
            card=json.loads((source/'card.json').read_text())
            profiles=json.loads((source/'profiles.json').read_text())
            baseline_card=copy.deepcopy(card);baseline_profiles=copy.deepcopy(profiles)
            del baseline_profiles['profiles']['frugal']
            baseline_card['data']['character_book']['entries']=[
                e for e in baseline_card['data']['character_book']['entries'] if e['id'] not in FRUGAL_ENTRIES]
            for example in baseline_card['data']['extensions']['assisthub']['examples']:
                example['profiles']=[p for p in example.get('profiles',[]) if p != 'frugal']
            (src/'card.json').write_text(json.dumps(baseline_card),encoding='utf-8')
            (src/'profiles.json').write_text(json.dumps(baseline_profiles),encoding='utf-8')
            (src/'runtime.yaml').write_bytes((source/'runtime.yaml').read_bytes())
            build=ROOT/'deploy/hermes/persona/build.py'
            for build_source,out,profile_ids in ((src,td/'old',list(baseline_profiles['profiles'])),(source,td/'new',list(profiles['profiles']))):
                subprocess.run([sys.executable,str(build),'build','--source',str(build_source),'--profiles',*profile_ids,'--output',str(out)],check=True,capture_output=True)
            for profile in baseline_profiles['profiles']:
                self.assertEqual((td/'old'/profile/'SOUL.md').read_text(),(td/'new'/profile/'SOUL.md').read_text())
                soul=(td/'new'/profile/'SOUL.md').read_text()
                self.assertIn('# '+card['data']['name']+'\n',soul)
                self.assertIn(card['data']['description'].strip(),soul)
                old=json.loads((td/'old'/profile/'bundle.json').read_text());new=json.loads((td/'new'/profile/'bundle.json').read_text())
                for key in ('overlay','runtime','examples_header'):self.assertEqual(old[key],new[key])
                # Exercise selection/compiler behavior, not only bundle metadata.
                for text in ('在吗','好烦啊睡不着','去查一下今天任务','帮我收一下这个链接','帮我查机票价格，直飞这张就好'):
                    fixture=td/'turn.json';fixture.write_text(json.dumps({'clock':'2026-09-27T20:00:00+08:00','messages':[{'role':'system','content':'SOUL'},{'role':'user','content':text}]}))
                    outputs=[]
                    for variant in ('old','new'):
                        output=subprocess.check_output([sys.executable,str(build),'inspect','--bundle',str(td/variant/profile/'bundle.json'),'--fixture',str(fixture)])
                        outputs.append(json.loads(output)['messages'])
                    self.assertEqual(*outputs)
            frugal=json.loads((td/'new/frugal/bundle.json').read_text());self.assertEqual(frugal['overlay']['mode_id'],'frugal')
            selected=json.loads(subprocess.check_output([sys.executable,str(build),'inspect','--bundle',str(td/'new/frugal/bundle.json'),'--fixture',str(fixture)]))
            self.assertIsNotNone(selected['messages'])
            self.assertIn('frugal-mode',sum(selected['report']['slots'].values(),[]))
