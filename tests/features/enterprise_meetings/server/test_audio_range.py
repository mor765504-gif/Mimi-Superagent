import importlib.util, unittest, tracemalloc, threading
from pathlib import Path
from server.features.enterprise_meetings import feature as mod
from server.app import App, Request
from server.shared.transport import ApiError
BASE='/api/features/enterprise_meetings/audio/'
class FakeHost:
 def __init__(self): self.reads=[];self.opened={};self.generation=1
 def call(self,op,p,auth):
  if op=='status': return {'version':'meeting-audio/1',**p,'availability':'available'}
  if op=='open':
   h='a'*32; self.opened[h]=(auth['principal'],self.generation,p['transcript_id'],p['revision']);return {'version':'meeting-audio/1',**p,'handle':h,'mime':'audio/wav','total_bytes':20*1024*1024+19,'sha256':'b'*64}
  h=p['handle']; row=self.opened.get(h)
  if not row: raise ApiError(410,'EXPIRED','expired')
  if auth['principal']!=row[0]: raise ApiError(403,'DENIED','denied')
  if self.generation!=row[1]: raise ApiError(410,'EXPIRED','expired')
  if op=='release': self.opened.pop(h);return {'version':'meeting-audio/1','released':True}
  if op=='read':
   self.reads.append((p['offset'],p['length']));return {'version':'meeting-audio/1','handle':h,'offset':p['offset'],'data':bytes([p['offset']%251])*p['length']}
  raise AssertionError(op)
class AudioRange(unittest.TestCase):
 def setUp(self):
  self.host=FakeHost();self.principal='p';self.app=App(services={'meeting_audio':self.host});self.app.auth_provider=lambda r:{'authenticated':True,'principal':self.principal,'profile':'x'};mod.register(self.app)
 def post(self,op,p):return self.app.handle(Request('POST',BASE+op,{}, {},p))[1]
 def read(self,h,rg):return self.app.handle(Request('GET',BASE+'stream',{'handle':[h]},{'Range':rg}))[1]
 def code(self,fn,n):
  with self.assertRaises(ApiError) as e:fn()
  self.assertEqual(e.exception.status,n)
 def test_long_audio_bounded_real_range(self):
  args={'transcript_id':'t','revision':2};self.assertEqual(self.post('status',args)['availability'],'available');self.assertEqual(self.host.reads,[])
  data=self.post('open',args);self.assertGreater(data['total_bytes'],16*1024*1024);self.assertEqual(self.host.reads,[]);h=data['handle']
  for start in [0,262144,17*1024*1024,20*1024*1024]:
   response=self.read(h,f'bytes={start}-');self.assertEqual(response.status,206);self.assertLessEqual(len(response.body),262144);self.assertEqual(response.headers['Accept-Ranges'],'bytes');self.assertTrue(response.headers['Content-Range'].startswith(f'bytes {start}-'))
  self.assertTrue(all(length<=262144 for _,length in self.host.reads))
  already_tracing=tracemalloc.is_tracing()
  if not already_tracing: tracemalloc.start()
  baseline,previous_peak=tracemalloc.get_traced_memory()
  for start in range(0,data['total_bytes'],262144):
   response=self.read(h,f'bytes={start}-');self.assertLessEqual(len(response.body),262144)
  _,peak=tracemalloc.get_traced_memory()
  if not already_tracing: tracemalloc.stop()
  self.assertLessEqual(peak,max(previous_peak,baseline+3*1024*1024))
  self.assertEqual(sum(length for _,length in self.host.reads[4:]),data['total_bytes'])
  print(f'long_trace_bytes={data["total_bytes"]} reads={len(self.host.reads)-4} max_chunk=262144 peak_bytes={peak}')
  self.assertTrue(self.post('release',{'handle':h})['released'])
 def test_denial_ranges_stale_release_and_no_leak(self):
  h=self.post('open',{'transcript_id':'t','revision':1})['handle'];self.code(lambda:self.read(h,'bytes=-4'),416);self.code(lambda:self.read(h,'bytes=4-2'),416);self.code(lambda:self.read(h,'bytes=999999999-'),416);self.code(lambda:self.read(h,'bytes=0-1,3-4'),416)
  self.principal='other';self.code(lambda:self.read(h,'bytes=0-4'),403);self.principal='p';self.host.generation=2;self.code(lambda:self.read(h,'bytes=0-4'),410)
  self.host.generation=1;self.code(lambda:self.read(h,'bytes=0-4'),410);h=self.post('open',{'transcript_id':'t','revision':1})['handle'];self.assertTrue(self.post('release',{'handle':h})['released']);self.code(lambda:self.read(h,'bytes=0-4'),410)
  self.code(lambda:self.post('open',{'transcript_id':'t','revision':1,'path':'secret'}),400)
 def test_release_while_host_read_is_inflight_discards_body(self):
  h=self.post('open',{'transcript_id':'t','revision':1})['handle']; entered=threading.Event();go=threading.Event();original=self.host.call;result=[]
  def call(op,p,auth):
   if op=='read':
    data=original(op,p,auth);entered.set();self.assertTrue(go.wait(3));return data
   return original(op,p,auth)
  self.host.call=call
  def reader():
   try:result.append(self.read(h,'bytes=0-4'))
   except ApiError as e:result.append(e.status)
  t=threading.Thread(target=reader);t.start();self.assertTrue(entered.wait(3));self.assertTrue(self.post('release',{'handle':h})['released']);go.set();t.join(3);self.assertFalse(t.is_alive());self.assertEqual(result,[410])
 def test_absent_and_unauthenticated(self):
  self.app.services.clear();self.assertEqual(self.post('status',{'transcript_id':'t','revision':1})['availability'],'unconfigured');self.code(lambda:self.post('open',{'transcript_id':'t','revision':1}),503)
  self.app.auth_provider=lambda r:None;self.code(lambda:self.post('status',{'transcript_id':'t','revision':1}),401)
if __name__=='__main__':unittest.main()
