import unittest
from server.app import App,Request
from server.shared.transport import ApiError
from server.features.enterprise_finance.feature import HostFinance,register

class RecoveryRoute(unittest.TestCase):
 def setUp(self):
  self.calls=[];self.payload=dict(document_id='doc',revision='r2',request_key='key',attempt=1,state='UNKNOWN',evidence_digest=None)
  def port(domain,request):
   self.calls.append((domain,request));return dict(version='c-f/1.0',outcome='success',reason=None,payload=self.payload.copy())
  self.app=App(services={'enterprise_finance':HostFinance(port,lambda auth:'trusted')});self.app.set_auth_provider(lambda _:dict(authenticated=True,principal='p',profile='profile'));register(self.app)
 def run_route(self,path,body,query=None):return self.app.handle(Request('POST','/api/features/enterprise_finance/revision/'+path,query or {},{},body))
 def test_context_accepts_only_named_optional_operations(self):
  from server.features.enterprise_access.feature import _project
  context=dict(version='enterprise-context/1',customer_id='c',principal_id='p',session_id='s',generation=1,capabilities=dict(finance='available',meetings='unconfigured',browser='unconfigured'))
  for operations in ({},{'revision_status':'available'},{'revision_status':'available','revision_resume':'unconfigured'}):
   result=_project(dict(context,operations=operations),dict(authenticated=True,principal='p',profile='profile'));self.assertEqual(result['operations'],operations)
  with self.assertRaises(ApiError):_project(dict(context,operations={'revision_other':'available'}),dict(authenticated=True,principal='p',profile='profile'))
 def test_status_and_resume_validate_identity(self):
  for path,operation in [('status','revision_status'),('resume','revision_resume')]:
   status,body=self.run_route(path,dict(document_id='doc',revision='r2',request_key='key'));self.assertEqual(status,200);self.assertEqual(body['payload'],self.payload);self.assertEqual(self.calls[-1][1]['operation'],operation)
 def test_bad_fields_fail_before_port(self):
  for body in [None,[],dict(document_id='doc',revision='r2',request_key='key',selector='x'),dict(document_id='doc',revision='r2',request_key=' '),dict(document_id='doc',revision='r2',request_key='x'*257),dict(document_id=True,revision='r2',request_key='k')]:
   with self.subTest(body=body):
    with self.assertRaises(ApiError) as err:self.run_route('status',body)
    self.assertEqual(err.exception.status,400)
  with self.assertRaises(ApiError) as err:self.run_route('resume',dict(document_id='doc',revision='r2',request_key='key'),{'x':['y']})
  self.assertEqual(err.exception.status,400);self.assertEqual(self.calls,[])
 def test_unauthenticated_or_missing_profile_is_denied_before_port(self):
  for auth in (None,dict(authenticated=True,principal='p',profile=None)):
   self.app.auth_provider=lambda _,auth=auth:auth
   with self.assertRaises(ApiError) as err:self.run_route('status',dict(document_id='doc',revision='r2',request_key='key'))
   self.assertEqual(err.exception.status,401)
  self.assertEqual(self.calls,[])
 def test_unicode_codepoint_limit_and_exact_envelope(self):
  key='🟢'*256;self.payload['request_key']=key
  self.assertEqual(self.run_route('status',dict(document_id='doc',revision='r2',request_key=key))[0],200)
  with self.assertRaises(ApiError) as err:self.run_route('status',dict(document_id='doc',revision='r2',request_key=key+'🟢'))
  self.assertEqual(err.exception.status,400)
 def test_complete_status_resume_replay_echoes_same_digest(self):
  self.payload.update(state='COMPLETE',evidence_digest='d'*64)
  body=dict(document_id='doc',revision='r2',request_key='key')
  first=self.run_route('status',body)[1];second=self.run_route('resume',body)[1];third=self.run_route('status',body)[1]
  self.assertEqual(first,second);self.assertEqual(second,third)
 def test_bad_success_is_502(self):
  for change in [dict(attempt=True),dict(attempt=2),dict(state='UNKNOWN',evidence_digest='a'*64),dict(state='COMPLETE',evidence_digest=None),dict(state='COMPLETE',evidence_digest='A'*64),dict(document_id='other'),dict(extra='x')]:
   with self.subTest(change=change):
    original=self.payload.copy();self.payload.update(change)
    with self.assertRaises(ApiError) as err:self.run_route('status',dict(document_id='doc',revision='r2',request_key='key'))
    self.assertEqual(err.exception.status,502);self.payload=original
  self.payload.update(state='COMPLETE',evidence_digest='a'*64);self.assertEqual(self.run_route('status',dict(document_id='doc',revision='r2',request_key='key'))[0],200)
if __name__=='__main__':unittest.main()
