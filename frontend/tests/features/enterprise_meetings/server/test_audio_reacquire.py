import importlib.util,unittest
from pathlib import Path
from server.features.enterprise_meetings import feature as mod
from server.app import App,Request
from server.shared.transport import ApiError
BASE='/api/features/enterprise_meetings/audio/'
class FakeHost:
 def __init__(self):self.ids={};self.n=0;self.reads=[];self.generation=1
 def call(self,op,p,auth):
  if op=='open':
   self.n+=1;h=f'{self.n:032x}';self.ids[h]=(auth['principal'],self.generation);return {'version':'meeting-audio/1',**p,'handle':h,'mime':'audio/wav','total_bytes':40000000,'sha256':'b'*64}
  if op=='status':return {'version':'meeting-audio/1',**p,'availability':'available'}
  h=p['handle'];row=self.ids.get(h)
  if row is None or row[1]!=self.generation:raise ApiError(410,'STALE','expired')
  if row[0]!=auth['principal']:raise ApiError(403,'DENIED','denied')
  if op=='release':self.ids.pop(h);return {'version':'meeting-audio/1','released':True}
  self.reads.append((h,p['offset'],p['length']));return {'version':'meeting-audio/1','handle':h,'offset':p['offset'],'data':b'x'*p['length']}
class Reacquire(unittest.TestCase):
 def setUp(self):
  self.host=FakeHost();self.principal='p';self.app=App(services={'meeting_audio':self.host});self.app.auth_provider=lambda _:{'authenticated':True,'principal':self.principal,'profile':'q'};mod.register(self.app)
 def post(self,op,data):return self.app.handle(Request('POST',BASE+op,{}, {},data))[1]
 def read(self,h):return self.app.handle(Request('GET',BASE+'stream',{'handle':[h]},{'Range':'bytes=0-9'}))[1]
 def test_stale_410_then_fresh_explicit_open(self):
  req={'transcript_id':'t','revision':1};h=self.post('open',req)['handle'];self.assertEqual(self.host.reads,[]);self.host.ids.pop(h)
  with self.assertRaises(ApiError) as e:self.read(h)
  self.assertEqual(e.exception.status,410);self.assertEqual(self.host.reads,[])
  with self.assertRaises(ApiError) as e:self.post('release',{'handle':h})
  self.assertEqual(e.exception.status,410);fresh=self.post('open',req)['handle'];self.assertNotEqual(h,fresh);self.assertEqual(self.host.reads,[]);self.assertEqual(self.read(fresh).body,b'x'*10)
  self.principal='other'
  with self.assertRaises(ApiError) as e:self.read(fresh)
  self.assertEqual(e.exception.status,403);self.assertEqual(len(self.host.reads),1)
  self.principal='p';self.host.generation+=1
  with self.assertRaises(ApiError) as e:self.read(fresh)
  self.assertEqual(e.exception.status,410);self.assertEqual(len(self.host.reads),1)
if __name__=='__main__':unittest.main()
