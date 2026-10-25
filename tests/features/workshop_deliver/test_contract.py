"""Cross-boundary smoke through actual I0 App -> U20 route -> real backend.
U17 is only a frozen call forwarding fixture; its producer is not yet available.
"""
import importlib.util
import os
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[3]
I0=Path(os.environ.get('UI26_I0_ROOT',str(ROOT.parent/'I0')))
sys.path.insert(0,str(I0))
sys.path.insert(0,str(ROOT/'.local/backend'))
from server.app import App, Request
from server.shared.transport import ApiError

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module
    spec.loader.exec_module(module)
    return module

backend_tests=load('u20_backend_fixture',ROOT/'.local/backend/tests/ui26/workshop_deliver/test_delivery.py')
route=load('u20_route',ROOT/'server/features/workshop_deliver/feature.py')

class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.fx=backend_tests.DeliveryTests('test_accepted_is_not_delivered_then_real_effect_and_readback')
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.app=App(root=ROOT,services={'workshop_control':self.fx.delivery,'workshop_deliver_repo_id':'r'})
        self.app.set_auth_provider(lambda request:self.fx.identity)
        route.register(self.app)

    def request(self,path,method='GET',body=None,query=None):
        return self.app.handle(Request(method,'/api/features/workshop_deliver/'+path,query or {},{},body))

    def test_real_registered_route_executes_and_same_id_recovers(self):
        status,view=self.request('binding',query={'task_id':['t1']})
        self.assertEqual((status,view['state']),(200,'READY'))
        status,result=self.request('execute','POST',{**self.fx.payload,'principal':'attacker','argv':['untrusted']})
        self.assertEqual((status,result['state']),(200,'SUCCEEDED'))
        status,result=self.request('reconcile','POST',self.fx.payload)
        self.assertEqual((status,result['op_id']),(200,'run1'))
        self.assertEqual((self.fx.root/'count').read_text().splitlines(),['run1'])

    def test_no_normal_fallback_and_no_identity_from_browser(self):
        self.app.auth_provider=None
        with self.assertRaises(ApiError) as error:self.request('execute','POST',self.fx.payload)
        self.assertEqual(error.exception.status,401)
        self.app.set_auth_provider(lambda req:self.fx.identity)
        self.app.services.clear()
        status,result=self.request('execute','POST',self.fx.payload)
        self.assertEqual(status,503)
        self.assertEqual(result['error']['code'],'workshop_control_unconfigured')
        self.assertFalse((self.fx.root/'count').exists())

    def test_registered_reads_and_material_authorization(self):
        status,resolved=self.request('artifact',query={'output_ref':['output:report']})
        self.assertEqual((status,resolved['task_id']),(200,'t1'))
        status,result=self.request('artifacts',query={'task_id':['t1']})
        self.assertEqual((status,result['items'][0]['name']),(200,'report.txt'))
        status,result=self.request('preview','POST',{'task_id':'t1','material_ref':self.fx.material})
        self.assertEqual((status,result['content_base64']),(200,'b2s='))
        self.fx.material_allowed=False
        status,result=self.request('preview','POST',{'task_id':'t1','material_ref':self.fx.material})
        self.assertEqual((status,result['error']['code']),(403,'material_forbidden'))
        status,result=self.request('github/refresh','POST',{'task_id':'t1'})
        self.assertEqual((status,self.fx.github_calls),(200,['refresh']))
        status,result=self.request('binding',query={'task_id':['t1','t2']})
        self.assertEqual(status,400)
