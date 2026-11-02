"""Actual I0 App and U17 WorkshopControl, with proposed U19 host extension.
The U17 patch is applied only to an in-memory module for contract verification.
"""
from pathlib import Path
import importlib.util
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent/'I0'
U17 = ROOT.parent/'U17'
sys.path.insert(0,str(I0))
from server.app import App, Request
from server.shared.transport import ApiError

spec=importlib.util.spec_from_file_location('u19_feature',ROOT/'server/features/workshop_accept/feature.py')
feature=importlib.util.module_from_spec(spec); spec.loader.exec_module(feature)
source=(U17/'server/shared/workshop_control.py').read_text()
source=source.replace('    client: object\n','    client: object\n    acceptance: object = None\n')
needle="        try:\n            if operation == 'snapshot':"
replacement="""        try:
            if operation in ('workshop_accept.current', 'workshop_accept.dispatch'):
                if binding.acceptance is None:
                    raise WorkshopError(503, 'ACCEPTANCE_COMPANION_UNAVAILABLE', 'U19 acceptance companion is not bound')
                if operation == 'workshop_accept.current':
                    return binding.acceptance.context(payload['task_id'], identity, payload.get('attempt_id'))
                return binding.acceptance.dispatch_acceptance(payload, identity)
            if operation == 'snapshot':"""
if needle not in source: raise RuntimeError('U17 source changed; patch needs producer review')
source=source.replace(needle,replacement)
producer=types.ModuleType('u19_patched_u17'); sys.modules[producer.__name__]=producer
exec(compile(source,str(U17/'server/shared/workshop_control.py'),'exec'),producer.__dict__)


class CompanionFixture:
    def __init__(self): self.calls=[]
    def context(self,task_id,identity,attempt_id):
        self.calls.append(('current',task_id,identity,attempt_id))
        return {'task_id':task_id,'accepted':False,'state':'NOT_REQUESTED'}
    def dispatch_acceptance(self,payload,identity):
        self.calls.append(('dispatch',payload,identity))
        return {'accepted':False,'state':'RUNNING','request_key':payload['request_key']}


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.companion=CompanionFixture()
        self.identity={'authenticated':True,'principal':'trusted','profile':{},'allowed_sessions':[],'allowed_seats':[]}
        self.control=producer.WorkshopControl({('trusted','r'):producer.HostBinding(client=object(),acceptance=self.companion)})
        self.app=App(root=ROOT,services={'workshop_control':self.control,'workshop_accept_repo_id':'r'})
        self.app.set_auth_provider(lambda r:self.identity)
        feature.register(self.app)
    def request(self,method,path,query=None,body=None):
        return self.app.handle(Request(method,path,query or {},{},json=body))
    def test_reads_and_dispatch_use_trusted_host(self):
        self.assertEqual(self.request('GET',feature.PREFIX+'/current',{'task_id':['t']})[0],200)
        body=dict(task_id='t',attempt_id='a',request_key='k',expected_revision=3,base_sha='base',candidate_sha='input',acceptance_refs=['g'])
        self.request('POST',feature.PREFIX+'/dispatch',body=body)
        self.assertEqual(self.companion.calls[-1][1]['repo_id'],'r')
        self.assertEqual(self.companion.calls[-1][2]['principal'],'trusted')
    def test_browser_identity_repo_argv_evidence_rejected(self):
        body=dict(task_id='t',attempt_id='a',request_key='k',expected_revision=3,base_sha='base',candidate_sha='input',acceptance_refs=['g'])
        for field in ('repo_id','principal','identity','argv','evidence'):
            with self.assertRaises(ApiError) as error:
                self.request('POST',feature.PREFIX+'/dispatch',body=dict(body,**{field:'forged'}))
            self.assertEqual(error.exception.status,400)
        self.assertEqual(self.companion.calls,[])
    def test_anonymous_and_foreign_binding_denied(self):
        self.identity={'authenticated':False}
        with self.assertRaises(ApiError) as e:self.request('GET',feature.PREFIX+'/current',{'task_id':['t']})
        self.assertEqual(e.exception.status,401)
        self.identity={'authenticated':True,'principal':'foreign'}
        with self.assertRaises(ApiError) as e:self.request('GET',feature.PREFIX+'/current',{'task_id':['t']})
        self.assertEqual(e.exception.status,403)
        self.assertEqual(self.companion.calls,[])
    def test_missing_producer_and_duplicate_query_fail_truthfully(self):
        self.app.services['workshop_control']=None
        with self.assertRaises(ApiError) as e:self.request('GET',feature.PREFIX+'/current',{'task_id':['t']})
        self.assertEqual(e.exception.status,503)
        with self.assertRaises(ApiError) as e:self.request('GET',feature.PREFIX+'/current',{'task_id':['t','other']})
        self.assertEqual(e.exception.status,400)

if __name__=='__main__':unittest.main()
