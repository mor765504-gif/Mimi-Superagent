"""Actual App routes, synthetic admitter; no native authority."""
import unittest
from server.app import App,Request
from server.features.enterprise_finance.feature import HostFinance,register
from server.shared.transport import ApiError
BASE='/api/features/enterprise_finance/import/'
class FakeActions:
 def __init__(self,events):self.events=events;self.valid=True
 def admit(self,*,selector,operation,request_id,identity):
  self.events.append(('admit',selector,operation,request_id,identity.copy()))
  if not self.valid or identity['profile']!='owner':raise PermissionError('secret profile')
  return {'payload':{'synthetic':'test'},'credential':'test-secret'}
class Admission(unittest.TestCase):
 def setUp(self):
  self.events=[];self.actions=FakeActions(self.events);self.auth={'authenticated':True,'principal':'p','profile':'owner'}
  def selector(auth):self.events.append(('selector',auth.copy()));return 'trusted-selector'
  def host(domain,request):
   self.events.append(('core',domain,request));return {'version':'c-f/1.0','outcome':'success','reason':None,'payload':{'request_id':'r','state':'AWAITING_PROCESSING'}}
  self.selector=selector;self.host=host;self.make(self.actions)
 def make(self,actions):
  self.app=App(services={'enterprise_finance':HostFinance(self.host,self.selector,approval_actions=actions)});self.app.set_auth_provider(lambda _:self.auth);register(self.app)
 def req(self,op,body):return self.app.handle(Request('POST',BASE+op,{}, {},body))[1]
 def test_approvals_forward_only_to_core(self):
  for op in ('approve_read','approve_processing'):
   self.events.clear();result=self.req(op,{'request_id':'r'});self.assertEqual([e[0] for e in self.events],['selector','admit','selector','core']);self.assertEqual(self.events[-1][2]['args'],{'request_id':'r','authenticated_action':{'payload':{'synthetic':'test'},'credential':'test-secret'}});self.assertEqual(self.events[1][2],'import_'+op);self.assertNotIn('test-secret',str(result));self.assertNotIn('trusted-selector',str(result))
 def test_forged_fields_and_anon_never_admit(self):
  for field in ('authenticated_action','action_id','selector'):
   with self.assertRaises(ApiError) as e:self.req('approve_read',{'request_id':'r',field:'forged'})
   self.assertEqual(e.exception.status,400)
  self.assertEqual(self.events,[]);self.auth=None
  with self.assertRaises(ApiError) as e:self.req('approve_read',{'request_id':'r'})
  self.assertEqual(e.exception.status,401);self.assertEqual(self.events,[])
 def test_missing_denied_stale_never_core(self):
  for mode in ('missing','foreign','stale'):
   self.events.clear();self.auth={'authenticated':True,'principal':'p','profile':'foreign' if mode=='foreign' else 'owner'};self.actions.valid=mode!='stale';self.make(None if mode=='missing' else self.actions)
   with self.subTest(mode=mode),self.assertRaises(ApiError) as e:self.req('approve_processing',{'request_id':'r'})
   self.assertIn(e.exception.status,(403,503));self.assertNotIn('secret',str(e.exception));self.assertFalse(any(x[0]=='core' for x in self.events))
 def test_host_echo_is_filtered_from_response(self):
  def host(domain,request):return {'version':'c-f/1.0','outcome':'success','reason':None,'payload':{'request_id':'r','state':'APPROVED','authenticated_action':request['args']['authenticated_action'],'selector':'trusted-selector'}}
  self.host=host;self.make(self.actions);result=self.req('approve_read',{'request_id':'r'});self.assertEqual(result['payload'],{'request_id':'r','state':'APPROVED'});self.assertNotIn('test-secret',str(result));self.assertNotIn('trusted-selector',str(result))
 def test_rejected_action_exception_is_opaque(self):
  def fail(**_):raise RuntimeError('/private/token')
  self.actions.admit=fail
  with self.assertRaises(ApiError) as error:self.req('approve_read',{'request_id':'r'})
  self.assertEqual(error.exception.status,503);self.assertNotIn('/private',str(error.exception));self.assertFalse(any(e[0]=='core' for e in self.events))
 def test_host_exception_never_leaks(self):
  def fail(*_):raise ApiError(403,'BAD','credential and selector /private')
  self.host=fail;self.make(self.actions)
  with self.assertRaises(ApiError) as error:self.req('approve_read',{'request_id':'r'})
  self.assertEqual(error.exception.status,403);self.assertNotIn('credential',str(error.exception));self.assertNotIn('/private',str(error.exception))
 def test_missing_profile_and_selector_refusal_before_admit(self):
  self.auth={'authenticated':True,'principal':'p','profile':None}
  with self.assertRaises(ApiError) as error:self.req('approve_read',{'request_id':'r'})
  self.assertEqual(error.exception.status,401);self.assertEqual(self.events,[])
  self.auth={'authenticated':True,'principal':'p','profile':'owner'}
  def deny(_):raise ApiError(403,'private-selector','/private')
  self.selector=deny;self.make(self.actions)
  with self.assertRaises(ApiError) as error:self.req('approve_read',{'request_id':'r'})
  self.assertEqual(error.exception.status,403);self.assertNotIn('/private',str(error.exception));self.assertEqual(self.events,[])
 def test_malformed_admitter_envelope_never_reaches_core(self):
  self.actions.admit=lambda **_: {'payload':{},'credential':''}
  with self.assertRaises(ApiError) as error:self.req('approve_read',{'request_id':'r'})
  self.assertEqual(error.exception.status,503);self.assertFalse(any(e[0]=='core' for e in self.events))
 def test_admitter_cannot_mutate_authenticated_identity(self):
  def admit(**kw):kw['identity']['profile']='tampered';return {'payload':{'synthetic':'test'},'credential':'test-secret'}
  self.actions.admit=admit;self.req('approve_read',{'request_id':'r'});self.assertEqual(self.auth['profile'],'owner');self.assertEqual(self.events[-2][1]['profile'],'owner')
 def test_core_explicit_late_generation_denial_is_opaque(self):
  class Denied(Exception):code='SERVICE_REJECTED'
  def denied(*_):raise Denied('credential selector /private')
  self.host=denied;self.make(self.actions)
  with self.assertRaises(ApiError) as error:self.req('approve_read',{'request_id':'r'})
  self.assertEqual(error.exception.status,403);self.assertNotIn('credential',str(error.exception))
 def test_status_without_admitter_unchanged(self):
  self.make(None);self.events.clear();self.req('status',{'request_id':'r'});self.assertEqual([x[0] for x in self.events],['selector','core']);self.assertEqual(self.events[-1][2]['args'],{'request_id':'r'})
 def test_selector_change_during_admission(self):
  count=[0]
  def selector(auth):count[0]+=1;return 'old' if count[0]==1 else 'new'
  self.selector=selector;self.make(self.actions)
  with self.assertRaises(ApiError) as e:self.req('approve_read',{'request_id':'r'})
  self.assertIn(e.exception.status,(403,503));self.assertFalse(any(x[0]=='core' for x in self.events))

class Composition(unittest.TestCase):
 def test_real_create_application_injects_explicit_port(self):
  import sys,types
  from unittest.mock import patch
  from server.shared.ui26_host import create_application
  def module(name,**values):
   m=types.ModuleType(name)
   for k,v in values.items():setattr(m,k,v)
   return m
  no_op=lambda *args,**kwargs:None
  compose=lambda *a,**kw:{'ui26.tool_contexts':{},'gu_renderer':types.SimpleNamespace(observe=no_op)}
  mods={'deploy.mimi_cli.ui26_host':module('deploy.mimi_cli.ui26_host',compose=compose,MemoryPort=no_op,NativeSessionOwnership=no_op),'server.features.mimi_today_brief.adapter':module('server.features.mimi_today_brief.adapter',BoundCoreTools=no_op),'server.features.mimi_memory.feature':module('server.features.mimi_memory.feature',MemoryBackend=no_op),'server.features.preferences.core_client':module('server.features.preferences.core_client',CorePreferences=no_op),'server.features.groups.feature':module('server.features.groups.feature',authorize_session=no_op)}
  action=FakeActions([]);original=HostFinance(lambda *a:None,lambda _: 'trusted')
  with patch.dict(sys.modules,mods),patch.object(App,'register_features'):
   app=create_application(object(),root='.',identity_for=no_op,verify_session=no_op,native_for=no_op,selectors={},services={'enterprise_finance':original},finance_approval_actions=action)
  self.assertIs(app.services['enterprise_finance'].approval_actions,action);self.assertIsNone(original.approval_actions)
 def test_composition_rejects_mismatched_service(self):
  from server.shared.ui26_host import _bind_finance_approval_actions
  with self.assertRaises(ValueError):_bind_finance_approval_actions(object(),FakeActions([]))

if __name__=='__main__':unittest.main()
