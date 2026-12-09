"""Actual I0 app request dispatch -> U13 routes -> real Core Store -> native renderer."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest

LAB=Path(__file__).resolve().parents[3]
I0=Path(os.environ.get('UI26_HOST_ROOT',str(LAB if (LAB/'server/app.py').is_file() else LAB.parent/'I0')))
sys.path.insert(0,str(I0))
sys.path.insert(0,str(LAB/'.local/backend/core'))
from server.app import App, Request
from server.shared.transport import ApiError
spec=importlib.util.spec_from_file_location('gu_feature',LAB/'server/features/gu_renderer/feature.py')
feature=importlib.util.module_from_spec(spec);spec.loader.exec_module(feature)
spec=importlib.util.spec_from_file_location('u13_backend',LAB/'.local/backend/deploy/hermes/ui26_blocks.py')
backend=importlib.util.module_from_spec(spec);spec.loader.exec_module(backend)
from assisthub_core.store import Store

class AdapterTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)
  self.store=Store(p/'core.db',p/'blobs')
  self.store.conn.executescript((LAB/'.local/backend/core/assisthub_core/ui26_schema_gu_renderer.sql').read_text())
  self.repo=backend.CoreBlockRepository(self.store,backend.NativeRenderer(LAB/'web/shared/genui/validate.mjs'))
  self.auth={'authenticated':True,'principal':'u13-test','profile':'private','allowed_sessions':['s13']}
  self.app=App(root=LAB,services={'gu_renderer':self.repo});self.app.set_auth_provider(lambda _:self.auth)
  feature.register(self.app)
  for seq,(name,data) in enumerate([('assistant.completed',{'content':'```mimi-ui\n<Card><Slider name="hours" value="2"/><Button turn="{hours}">Go</Button></Card>\n```'}),('run.completed',{})],1):
   self.repo.observe({'name':name,'payload':{'session_id':'s13','message_id':'m13','run_id':'r13','seq':seq,**data}},self.auth)
 def tearDown(self):self.store.close();self.tmp.cleanup()
 def request(self,method,path,body=None,query=None):return self.app.handle(Request(method,path,query or {},{},body))
 def test_state_update_and_history_through_actual_routes(self):
  status,result=self.request('GET','/api/features/gu_renderer/blocks',query={'session_id':['s13']})
  self.assertEqual(status,200);self.assertTrue(result['records'][0]['blocks'][0]['actions_enabled'])
  payload={'session_id':'s13','message_id':'m13','block_id':'ui_0','name':'hours','value':3,'expected_version':0}
  _,updated=self.request('PUT','/api/features/gu_renderer/state',payload)
  self.assertEqual(updated['record']['blocks'][0]['state']['hours'],3)
  with self.assertRaises(ApiError) as ctx:self.request('PUT','/api/features/gu_renderer/state',payload)
  self.assertEqual(ctx.exception.status,409)
  _,loaded=self.request('GET','/api/features/gu_renderer/blocks',query={'session_id':['s13'],'message_id':['m13']})
  self.assertEqual(loaded,updated)
 def test_browser_cannot_claim_completion_or_identity(self):
  for bad in [{'status':'complete'},{'principal':'other'},{'raw_markup':'<Button/>'}]:
   with self.assertRaises(ApiError) as ctx:self.request('PUT','/api/features/gu_renderer/state',bad)
   self.assertEqual(ctx.exception.status,400)
  self.auth={**self.auth,'allowed_sessions':[]}
  with self.assertRaises(ApiError) as ctx:self.request('GET','/api/features/gu_renderer/blocks',query={'session_id':['s13']})
  self.assertEqual(ctx.exception.status,403)
 def test_missing_backend_and_anonymous_are_truthful(self):
  self.app.services.clear()
  with self.assertRaises(ApiError) as ctx:self.request('GET','/api/features/gu_renderer/blocks',query={'session_id':['s13']})
  self.assertEqual(ctx.exception.status,503)
  self.auth=None
  with self.assertRaises(ApiError) as ctx:self.request('GET','/api/features/gu_renderer/blocks',query={'session_id':['s13']})
  self.assertEqual(ctx.exception.status,401)

if __name__=='__main__':unittest.main()
