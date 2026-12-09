"""HTTP mapping against a controlled code-only Core port; no backend import."""
import base64,hashlib,http.client,json,threading,unittest
from server.app import App,create_server
from server.features.enterprise_access.feature import HostAccess
from server.features.enterprise_finance.feature import HostFinance,register

PDF=b'%PDF-fixture'
SECRET='private-path ticket signer selector core-handle'
class CodeError(Exception):
 def __init__(self,code):super().__init__(SECRET);self.code=code
class Mapping(unittest.TestCase):
 def setUp(self):
  self.code=None;self.fail_op=None;self.calls=[];self.auth={'authenticated':True,'principal':'p','profile':'profile'}
  context=dict(version='enterprise-context/1',customer_id='c',principal_id='p',session_id='s',generation=1,capabilities=dict(finance='available',meetings='unconfigured',browser='unconfigured'))
  def host(domain,request):
   if domain=='enterprise_access':return context
   op=request['operation'];self.calls.append(op)
   if op==self.fail_op:raise CodeError(self.code)
   if op=='original_open':p=dict(handle='private-core-handle',document_id='d',revision='r1',locator=dict(kind='page',page=2),mime='application/pdf',size=len(PDF),sha256=hashlib.sha256(PDF).hexdigest(),expires_in_s=60)
   elif op=='original_read':
    a=request['args'];part=PDF[a['offset']:a['offset']+a['length']];p=dict(handle='private-core-handle',offset=a['offset'],data_base64=base64.b64encode(part).decode(),total_bytes=len(PDF),eof=a['offset']+len(part)==len(PDF))
   elif op=='original_release':p={'released':True}
   else:raise AssertionError('unexpected success path')
   return dict(version='c-f/1.0',outcome='success',reason=None,payload=p)
  app=App(services={'enterprise_finance':HostFinance(host,lambda a:'private-selector'),'enterprise_access':HostAccess(host,lambda a:'private-selector')});app.set_auth_provider(lambda _:self.auth);register(app)
  self.app=app;self.server=create_server(app,0);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
 def close(self):self.server.shutdown();self.server.server_close();self.thread.join()
 def request(self,method,path,body=None):
  conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=3);raw=None if body is None else json.dumps(body);conn.request(method,path,raw,{'Content-Type':'application/json'} if raw is not None else {});resp=conn.getresponse();status=resp.status;data=resp.read();conn.close();return status,json.loads(data)
 def check(self,method,path,body,op,code,status):
  self.fail_op=op;self.code=code;before=self.calls.count(op);actual,payload=self.request(method,path,body);self.assertEqual(actual,status);self.assertEqual(self.calls.count(op),before+1);[self.assertNotIn(secret,json.dumps(payload)) for secret in ('private-path','ticket','signer','selector','core-handle')];return payload['error']
 def test_bad_request_for_revision_answer_export_and_download(self):
  for path,body,op,method in [('/revision',{'document_id':'d','revision':'old'},'get_revision','POST'),('/revise',{'document_id':'d','revision':'old','cell':{},'text':'x','request_key':'k'},'revise','POST'),('/answer',{'question':'q','revision':'old'},'answer','POST'),('/export',{'revision':'old','idempotencyKey':'k'},'export','POST'),('/download?export_id=abc',None,'download','GET')]:
   with self.subTest(op=op):
    error=self.check(method,'/api/features/enterprise_finance'+path,body,op,'BAD_REQUEST',400);self.assertIn('刷新',error['message']);self.assertNotEqual(error['code'],'FINANCE_UNAVAILABLE')
 def test_rejected_unavailable_unknown_codes(self):
  for code,status in [('SERVICE_REJECTED',403),('SERVICE_UNAVAILABLE',503),('UNKNOWN_OP',503),('UNRECOGNIZED',503),(None,503)]:
   with self.subTest(code=code):self.check('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'},'answer',code,status)
 def test_anonymous_and_invalid_shape_never_reach_host(self):
  self.auth=None;status,_=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'});self.assertEqual(status,401);self.assertEqual(self.calls,[])
  self.auth={'authenticated':True,'principal':'p','profile':'profile'};status,_=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1','selector':'forged'});self.assertEqual(status,400);self.assertEqual(self.calls,[])
 def test_viewer_open_maps_codes_and_hides_handle(self):
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4))
  for code,status in [('BAD_REQUEST',400),('SERVICE_REJECTED',403),('SERVICE_UNAVAILABLE',503)]:
   with self.subTest(code=code):self.check('POST','/api/features/enterprise_finance/viewer/open',body,'original_open',code,status)
 def test_viewer_read_bad_request_releases_and_returns_no_bytes(self):
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4));status,opened=self.request('POST','/api/features/enterprise_finance/viewer/open',body);self.assertEqual(status,200);ident=opened['viewer_id'];self.assertNotIn('handle',opened)
  error=self.check('GET',f'/api/features/enterprise_finance/viewer/read?viewer_id={ident}&offset=0&length=4',None,'original_read','BAD_REQUEST',400);self.assertNotIn('private',json.dumps(error));self.assertIn('original_release',self.calls)
  self.fail_op=None;status,_=self.request('GET',f'/api/features/enterprise_finance/viewer/read?viewer_id={ident}&offset=0&length=4');self.assertEqual(status,403)
 def test_host_failure_never_decodes_download_or_viewer_bytes(self):
  from unittest.mock import patch
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4))
  status,opened=self.request('POST','/api/features/enterprise_finance/viewer/open',body);self.assertEqual(status,200)
  with patch('server.features.enterprise_finance.feature.base64.b64decode',side_effect=AssertionError('unexpected decode')) as decode:
   self.check('GET','/api/features/enterprise_finance/download?export_id=abc',None,'download','BAD_REQUEST',400)
   self.check('GET',f'/api/features/enterprise_finance/viewer/read?viewer_id={opened["viewer_id"]}&offset=0&length=4',None,'original_read','BAD_REQUEST',400)
   decode.assert_not_called()
 def test_transport_failure_has_no_secret(self):
  def offline(domain,request):raise OSError(SECRET)
  self.app.services['enterprise_finance'].host_call=offline
  status,payload=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'})
  self.assertEqual(status,503);self.assertNotIn(SECRET,json.dumps(payload))
 def test_uncoded_remote_value_error_is_unavailable_and_local_contract_preserved(self):
  def broken(domain,request):raise ValueError(SECRET)
  self.app.services['enterprise_finance'].host_call=broken
  status,body=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'})
  self.assertEqual(status,503);self.assertNotIn(SECRET,json.dumps(body))
  class Local:
   def call(self,operation,args,auth):raise ValueError('local invalid')
  self.app.services['enterprise_finance']=Local()
  status,body=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'})
  self.assertEqual(status,409);self.assertEqual(body['error']['code'],'FINANCE_REQUEST_REJECTED')
 def test_uncoded_host_os_permission_is_unavailable_on_all_routes(self):
  from unittest.mock import patch
  service=self.app.services['enterprise_finance'];original=service.host_call
  def failed(domain,request):
   if domain=='enterprise_access':return original(domain,request)
   if request['operation']=='original_release':return original(domain,request)
   raise PermissionError(13,'blocked private ticket signer','/private/path')
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4))
  status,opened=self.request('POST','/api/features/enterprise_finance/viewer/open',body);self.assertEqual(status,200)
  service.host_call=failed
  requests=[('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'}),('POST','/api/features/enterprise_finance/export',{'revision':'r1','idempotencyKey':'k'}),('GET','/api/features/enterprise_finance/download?export_id=abc',None),('POST','/api/features/enterprise_finance/viewer/open',body),('GET',f'/api/features/enterprise_finance/viewer/read?viewer_id={opened["viewer_id"]}&offset=0&length=4',None)]
  with patch('server.features.enterprise_finance.feature.base64.b64decode',side_effect=AssertionError('unexpected decode')) as decode:
   for method,path,payload in requests:
    with self.subTest(path=path):
     status,response=self.request(method,path,payload);self.assertEqual(status,503);text=json.dumps(response)
     for secret in ('/private/path','ticket','signer','private-selector','private-core-handle'):self.assertNotIn(secret,text)
   decode.assert_not_called()
  self.assertIn('original_release',self.calls)
 def test_uncoded_local_and_selector_permission_denials_remain_403(self):
  from contextlib import contextmanager
  from server.features.enterprise_finance.feature import TrustedFinance
  @contextmanager
  def denied(auth):
   raise PermissionError('local denied')
   yield
  self.app.services['enterprise_finance']=TrustedFinance(denied)
  status,_=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'});self.assertEqual(status,403)
  def reject(auth):raise PermissionError('identity denied')
  self.app.services['enterprise_finance']=HostFinance(lambda d,r:None,reject)
  status,_=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'});self.assertEqual(status,403)
 def test_cf_denial_and_invalid_success_remain_strict(self):
  service=self.app.services['enterprise_finance']
  denial=dict(version='c-f/1.0',outcome='denial',reason='denied',payload=None)
  service.host_call=lambda domain,request:denial
  status,body=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'})
  self.assertEqual((status,body),(200,denial))
  service.host_call=lambda domain,request:dict(version='c-f/1.0',outcome='success',reason=None,payload={'revision':'wrong','answer':'x','citations':[]})
  status,body=self.request('POST','/api/features/enterprise_finance/answer',{'question':'q','revision':'r1'})
  self.assertEqual(status,502);self.assertEqual(body['error']['code'],'INVALID_FINANCE_RESPONSE')
 def test_malformed_viewer_range_before_core(self):
  status,_=self.request('GET','/api/features/enterprise_finance/viewer/read?viewer_id=00000000000000000000000000000000&offset=0&length=262145');self.assertEqual(status,400);self.assertEqual(self.calls,[])
if __name__=='__main__':unittest.main()
