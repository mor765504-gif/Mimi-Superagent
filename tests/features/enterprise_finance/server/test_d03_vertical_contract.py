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

class Epoch7Context(unittest.TestCase):
 def test_current_generation_projection(self):
  from server.features.enterprise_access.feature import _project
  auth={'principal':'alice'}
  source={'version':'enterprise-context/1','session_id':'s','customer_id':'c','principal_id':'alice','generation':4,'capabilities':{'finance':'available','meetings':'available','browser':'unconfigured'}}
  self.assertEqual(_project(source,auth)['generation'],4)
  source['generation']=True
  with self.assertRaises(ApiError): _project(source,auth)


class WatchPortContract(unittest.TestCase):
 def test_snapshot_and_terminal_via_owned_watch(self):
  import queue
  from server.features.enterprise_access.feature import HostAccess
  context={'version':'enterprise-context/1','customer_id':'c','principal_id':'p','session_id':'s','generation':1,'capabilities':{'finance':'available','meetings':'unconfigured','browser':'unconfigured'}}
  class Watch:
   def __init__(self):
    self.q=queue.Queue();self.q.put({'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'epoch','sequence':0,'context':context});self.closed=False
   def next_frame(self):return self.q.get(timeout=2)
   def close(self):self.closed=True
  watch=Watch();service=HostAccess(lambda *args:context,lambda auth:'private-selector',watch_factory=lambda selector:watch,poll_wait=.05)
  auth={'authenticated':True,'principal':'p','profile':'profile'}
  try:
   opened=service.open_watch(auth);self.assertEqual(opened['context']['generation'],1)
   pending=service.poll_watch(auth,opened['watch_id'],'epoch',0);self.assertEqual(pending['type'],'pending')
   watch.q.put({'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'epoch','sequence':1,'reason':'binding_changed'})
   import time
   for _ in range(50):
    frame=service.poll_watch(auth,opened['watch_id'],'epoch',0)
    if frame['type']!='pending':break
    time.sleep(.01)
   self.assertEqual(frame['reason'],'binding_changed');self.assertEqual(frame['sequence'],1);self.assertTrue(watch.closed)
  finally:service.close()

class WatchNegative(unittest.TestCase):
 def test_malformed_terminal_and_auth_change_close_port(self):
  import queue,time
  from server.features.enterprise_access.feature import HostAccess
  context={'version':'enterprise-context/1','customer_id':'c','principal_id':'p','session_id':'s','generation':1,'capabilities':{'finance':'available','meetings':'unconfigured','browser':'unconfigured'}}
  class Watch:
   def __init__(self):self.q=queue.Queue();self.q.put({'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'e','sequence':0,'context':context});self.closed=False
   def next_frame(self):return self.q.get(timeout=2)
   def close(self):self.closed=True
  ports=[]
  def make(selector):w=Watch();ports.append(w);return w
  service=HostAccess(lambda *a:context,lambda auth:'selector',watch_factory=make,poll_wait=.03)
  auth={'authenticated':True,'principal':'p','profile':'profile'}
  try:
   first=service.open_watch(auth);ports[-1].q.put({'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'e','sequence':2,'reason':'revoked'})
   for _ in range(50):
    try:service.poll_watch(auth,first['watch_id'],'e',0)
    except ApiError as error: status=error.status;break
    time.sleep(.01)
   else:self.fail('bad sequence was not rejected')
   self.assertEqual(status,503);self.assertTrue(ports[-1].closed)
   second=service.open_watch(auth)
   with self.assertRaises(ApiError) as denied:service.poll_watch(dict(auth,profile='other'),second['watch_id'],'e',0)
   self.assertEqual(denied.exception.status,403);self.assertTrue(ports[-1].closed)
  finally:service.close()
 def test_authenticated_http_watch(self):
  import queue,threading,urllib.request,json
  from server.app import create_server
  from server.features.enterprise_access.feature import HostAccess,register as register_access
  context={'version':'enterprise-context/1','customer_id':'c','principal_id':'p','session_id':'s','generation':1,'capabilities':{'finance':'available','meetings':'unconfigured','browser':'unconfigured'}}
  class Watch:
   def __init__(self):self.q=queue.Queue();self.q.put({'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'epoch','sequence':0,'context':context})
   def next_frame(self):return self.q.get(timeout=3)
   def close(self):pass
  port=Watch();service=HostAccess(lambda *args:context,lambda a:'private',watch_factory=lambda s:port,poll_wait=.05)
  app=App(services={'enterprise_access':service});app.set_auth_provider(lambda _:dict(authenticated=True,principal='p',profile='profile'));register_access(app)
  http=create_server(app,0);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
  def post(path,body):
   request=urllib.request.Request('http://127.0.0.1:%s/api/features/enterprise_access/watch/'%http.server_port+path,data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
   with urllib.request.urlopen(request,timeout=3) as response:return json.load(response)
  try:
   opened=post('open',{}); args={'watch_id':opened['watch_id'],'stream_epoch':'epoch','sequence':0}
   self.assertEqual(post('poll',args)['type'],'pending')
   port.q.put({'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'epoch','sequence':1,'reason':'source_eof'})
   self.assertEqual(post('poll',args)['reason'],'source_eof')
   self.assertEqual(post('close',args),{'closed':True})
  finally:service.close();http.shutdown();http.server_close();thread.join()

class WatchBoundary(unittest.TestCase):
 def test_snapshot_current_scope_mismatch_and_eof_fail_closed(self):
  from server.features.enterprise_access.feature import HostAccess
  context={'version':'enterprise-context/1','customer_id':'c','principal_id':'p','session_id':'s','generation':1,'capabilities':{'finance':'available','meetings':'unconfigured','browser':'unconfigured'}}
  class Closed:
   def __init__(self,generation):self.generation=generation;self.n=0;self.closed=False
   def next_frame(self):
    self.n+=1
    if self.n==1:return {'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'e','sequence':0,'context':dict(context,generation=self.generation)}
    raise EOFError()
   def close(self):self.closed=True
  auth={'authenticated':True,'principal':'p','profile':'profile'}
  bad=Closed(2);service=HostAccess(lambda *a:context,lambda a:'private',watch_factory=lambda selector:bad,poll_wait=.05)
  try:
   with self.assertRaises(ApiError) as error:service.open_watch(auth)
   self.assertEqual(error.exception.status,503);self.assertTrue(bad.closed)
  finally:service.close()
 def test_capacity_is_bounded_and_close_interrupts_all(self):
  import queue
  from server.features.enterprise_access.feature import HostAccess
  context={'version':'enterprise-context/1','customer_id':'c','principal_id':'p','session_id':'s','generation':1,'capabilities':{'finance':'available','meetings':'unconfigured','browser':'unconfigured'}}
  class Watch:
   def __init__(self):self.q=queue.Queue();self.q.put({'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'e','sequence':0,'context':context});self.closed=False
   def next_frame(self):
    value=self.q.get(timeout=5)
    if value is None:raise EOFError()
    return value
   def close(self):self.closed=True;self.q.put(None)
  ports=[]
  def factory(selector):w=Watch();ports.append(w);return w
  service=HostAccess(lambda *a:context,lambda a:'private',watch_factory=factory,poll_wait=.05);auth={'authenticated':True,'principal':'p','profile':'profile'}
  try:
   for _ in range(128):service.open_watch(auth)
   with self.assertRaises(ApiError) as full:service.open_watch(auth)
   self.assertEqual(full.exception.status,503);self.assertEqual(len(ports),128)
  finally:service.close()
  self.assertTrue(all(p.closed for p in ports))
 def test_abandoned_watch_idle_lease_releases_port(self):
  import queue,time
  from server.features.enterprise_access.feature import HostAccess
  context={'version':'enterprise-context/1','customer_id':'c','principal_id':'p','session_id':'s','generation':1,'capabilities':{'finance':'available','meetings':'unconfigured','browser':'unconfigured'}}
  class Watch:
   def __init__(self):self.q=queue.Queue();self.q.put({'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'e','sequence':0,'context':context});self.closed=False
   def next_frame(self):
    value=self.q.get(timeout=2)
    if value is None:raise EOFError()
    return value
   def close(self):self.closed=True;self.q.put(None)
  port=Watch();service=HostAccess(lambda *a:context,lambda a:'private',watch_factory=lambda s:port,poll_wait=.01,idle_timeout=.08,max_lifetime=.2)
  try:
   opened=service.open_watch({'authenticated':True,'principal':'p','profile':'profile'})
   for _ in range(100):
    if port.closed:break
    time.sleep(.01)
   self.assertTrue(port.closed)
   with self.assertRaises(ApiError):service.poll_watch({'authenticated':True,'principal':'p','profile':'profile'},opened['watch_id'],'e',0)
  finally:service.close()


class WatchRotation(unittest.TestCase):
 def test_selector_rotation_delivers_identity_free_terminal(self):
  import queue
  from server.features.enterprise_access.feature import HostAccess
  context={'version':'enterprise-context/1','customer_id':'c','principal_id':'p','session_id':'s','generation':1,'capabilities':{'finance':'available','meetings':'unconfigured','browser':'unconfigured'}}
  class Watch:
   def __init__(self):self.q=queue.Queue();self.q.put({'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'e','sequence':0,'context':context})
   def next_frame(self):return self.q.get(timeout=2)
   def close(self):pass
  watch=Watch();current={'selector':'old'};auth={'authenticated':True,'principal':'p','profile':'profile'}
  service=HostAccess(lambda *args:context,lambda a:current['selector'],watch_factory=lambda _:watch,poll_wait=.1)
  try:
   opened=service.open_watch(auth);current['selector']='new';watch.q.put({'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'e','sequence':1,'reason':'binding_changed'})
   frame=service.poll_watch(auth,opened['watch_id'],'e',0)
   self.assertEqual(frame,{'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'e','sequence':1,'reason':'binding_changed'})
  finally:service.close()

 def test_selector_rotates_before_terminal_arrives(self):
  import queue,threading
  from server.features.enterprise_access.feature import HostAccess
  context={'version':'enterprise-context/1','customer_id':'c','principal_id':'p','session_id':'s','generation':1,'capabilities':{'finance':'available','meetings':'unconfigured','browser':'unconfigured'}}
  class Watch:
   def __init__(self):self.q=queue.Queue();self.q.put({'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'e','sequence':0,'context':context})
   def next_frame(self):return self.q.get(timeout=3)
   def close(self):pass
  watch=Watch();current={'selector':'old'};auth={'authenticated':True,'principal':'p','profile':'profile'}
  service=HostAccess(lambda *args:context,lambda a:current['selector'],watch_factory=lambda _:watch,poll_wait=.03)
  try:
   opened=service.open_watch(auth);current['selector']='new'
   timer=threading.Timer(.12,lambda:watch.q.put({'version':'enterprise-watch/1','type':'invalidate','stream_epoch':'e','sequence':1,'reason':'binding_changed'}));timer.start()
   frame=service.poll_watch(auth,opened['watch_id'],'e',0);timer.join()
   self.assertEqual((frame['type'],frame['sequence'],frame['reason']),('invalidate',1,'binding_changed'))
  finally:service.close()

if __name__=='__main__':unittest.main()
