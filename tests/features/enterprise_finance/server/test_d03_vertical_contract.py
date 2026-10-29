import unittest
from server.app import App, Request, Response
from server.shared.transport import ApiError
from server.features.enterprise_finance.feature import register
class Contract(unittest.TestCase):
 def test_download_requires_host_bytes(self):
  class Service:
   def call(self, op, args, auth):
    self.seen=(op,args,auth['principal'])
    return {'version':'c-f/1.0','outcome':'success','reason':None,'payload':{'export_id':'abc','revision':'r1','data':'e30=','sha256':'44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a'}}
  svc=Service(); app=App(services={'enterprise_finance':svc});app.set_auth_provider(lambda _:dict(authenticated=True,principal='p'));register(app)
  _, result=app.handle(Request('GET','/api/features/enterprise_finance/download',{'export_id':['abc']},{}))
  self.assertIsInstance(result,Response);self.assertEqual(result.body,b'{}');self.assertEqual(svc.seen[:2],('download',{'export_id':'abc'}))
 def test_download_rejects_corrupt_bytes_and_extra_query(self):
  class Service:
   def call(self, op, args, auth):
    return {'version':'c-f/1.0','outcome':'success','reason':None,'payload':{'export_id':'abc','revision':'r1','data':'e30=','sha256':'0'*64}}
  app=App(services={'enterprise_finance':Service()});app.set_auth_provider(lambda _:dict(authenticated=True,principal='p'));register(app)
  with self.assertRaises(ApiError) as bad:app.handle(Request('GET','/api/features/enterprise_finance/download',{'export_id':['abc']},{}))
  self.assertEqual(bad.exception.status,503)
  with self.assertRaises(ApiError) as extra:app.handle(Request('GET','/api/features/enterprise_finance/download',{'export_id':['abc'],'customer':['x']},{}))
  self.assertEqual(extra.exception.status,400)
if __name__=='__main__':unittest.main()
