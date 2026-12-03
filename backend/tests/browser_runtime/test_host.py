import asyncio,base64,struct,threading,unittest,zlib
from concurrent.futures import ThreadPoolExecutor
from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from adapters.browser_runtime.host import BrowserHostService,BrowserHostError

def png(w,h):
 def chunk(t,d):return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
 return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+b'\0'*(w*3))*h))+chunk(b'IEND',b'')

class Engine:
 def __init__(self):self.calls=[];self.fail=False
 async def screenshot(self):self.calls.append(('frame',threading.get_ident()));return png(4,3)
 async def click(self,x,y):
  self.calls.append(('click',threading.get_ident(),x,y))
  if self.fail:raise RuntimeError('effect uncertainty')
 async def key(self,key):self.calls.append(('key',threading.get_ident(),key))
 async def navigate(self,url):self.calls.append(('navigate',threading.get_ident(),url))
 async def close(self):self.calls.append(('close',threading.get_ident()))

class HostTest(unittest.TestCase):
 def setUp(self):
  self.loop=asyncio.new_event_loop();self.thread=threading.Thread(target=self.loop.run_forever);self.thread.start()
  while not self.loop.is_running():pass
  self.allowed=True;self.identity={'authenticated':True,'principal':'p','profile':'q'}
  self.service=BrowserHostService(self.loop,lambda principal,profile,session_id:self.allowed)
  token=lambda n:'opaque:'+format(n,'032x')
  self.ref=dict(customer_domain=token(1),identity=token(2),profile_ref=token(3),runtime_instance=token(4),generation=1,control_owner=token(2))
  self.engine=Engine();self.authority=AtomicSessionAuthority(self.ref,self.engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  self.bound=BoundBrowserSession(self.engine,self.authority,self.ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  self.closed=[]
  asyncio.run_coroutine_threadsafe(self.service.register(principal='p',profile='q',session_id='s',reference=self.ref,bound=self.bound,authority=self.authority,viewport={'width':4,'height':3},close_callback=lambda:self.closed.append('closed')),self.loop).result(3)
 def tearDown(self):
  try:
   asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop).result(3)
  except BrowserHostError as error:self.assertEqual(error.code,'BROWSER_UNKNOWN')
  finally:self.loop.call_soon_threadsafe(self.loop.stop);self.thread.join(3);self.loop.close()
 def call(self,op,payload,identity=None):return self.service.call(op,payload,identity or self.identity)
 def test_default_open_frame_takeover_exclusion_release(self):
  self.assertEqual(self.call('context',{'session_id':'s'})['availability'],'available');self.assertEqual(self.engine.calls,[])
  a=self.call('open',{'session_id':'s'});b=self.call('open',{'session_id':'s'});self.assertEqual(a['control'],'agent');self.assertEqual(self.engine.calls,[])
  frame=self.call('frame',{'handle':a['handle'],'generation':1});self.assertEqual(base64.b64decode(frame['frame']['data_base64']),png(4,3))
  owned=self.call('takeover',{'handle':a['handle'],'generation':1});self.assertEqual((owned['generation'],owned['control']),(2,'self'))
  self.assertEqual(self.call('status',{'handle':b['handle']})['control'],'other')
  with self.assertRaises(BrowserHostError) as err:self.call('input',dict(handle=b['handle'],generation=2,kind='key',key='x'))
  self.assertEqual(err.exception.status,403)
  got=self.call('input',dict(handle=a['handle'],generation=2,kind='click',x=1,y=2));self.assertEqual(got['generation'],2)
  release=self.call('release',dict(handle=a['handle'],generation=2));self.assertEqual((release['generation'],release['control']),(3,'agent'))
  with self.assertRaises(BrowserHostError) as err:self.call('input',dict(handle=a['handle'],generation=2,kind='key',key='x'))
  self.assertEqual(err.exception.status,409);self.assertTrue(all(c[1]==self.thread.ident for c in self.engine.calls))
 def test_wrong_scope_revoked_and_bad_payload(self):
  a=self.call('open',{'session_id':'s'})
  with self.assertRaises(BrowserHostError) as e:self.call('status',{'handle':a['handle']},{'authenticated':True,'principal':'other','profile':'q'})
  self.assertEqual(e.exception.status,403)
  with self.assertRaises(BrowserHostError) as e:self.call('input',dict(handle=a['handle'],generation=True,kind='key',key='x'))
  self.assertEqual(e.exception.status,400)
  self.allowed=False
  with self.assertRaises(BrowserHostError) as e:self.call('frame',dict(handle=a['handle'],generation=1))
  self.assertEqual(e.exception.status,403);self.assertEqual(self.engine.calls,[])
 def test_uncertain_effect_latches_unknown(self):
  a=self.call('open',{'session_id':'s'});s=self.call('takeover',dict(handle=a['handle'],generation=1));self.engine.fail=True
  with self.assertRaises(BrowserHostError) as e:self.call('input',dict(handle=a['handle'],generation=s['generation'],kind='click',x=1,y=1))
  self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
  with self.assertRaises(BrowserHostError) as e:self.call('input',dict(handle=a['handle'],generation=s['generation'],kind='key',key='x'))
  self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')

 def test_competing_takeover_and_agent_same_fence(self):
  first=self.call('open',{'session_id':'s'});second=self.call('open',{'session_id':'s'});gate=threading.Barrier(2)
  def claim(item):
   gate.wait()
   try:return self.call('takeover',dict(handle=item['handle'],generation=1))
   except BrowserHostError as exc:return exc
  with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(claim,(first,second)))
  wins=[v for v in results if isinstance(v,dict)];losers=[v for v in results if isinstance(v,BrowserHostError)]
  self.assertEqual(len(wins),1);self.assertEqual(losers[0].code,'BROWSER_STALE')
  current=asyncio.run_coroutine_threadsafe(self.authority.query(),self.loop).result(3)['session']
  future=asyncio.run_coroutine_threadsafe(self.service.agent_call(principal='p',profile='q',session_id='s',reference=current,operation='key',payload={'key':'A'}),self.loop)
  with self.assertRaises(BrowserHostError) as denied:future.result(3)
  self.assertEqual(denied.exception.code,'BROWSER_DENIED');self.assertEqual(self.engine.calls,[])
 def test_expiry_cannot_release_a_newer_owner(self):
  now=[100.0];self.service.clock=lambda:now[0]
  first=self.call('open',{'session_id':'s'});self.call('takeover',dict(handle=first['handle'],generation=1))
  now[0]=105;second=self.call('open',{'session_id':'s'});self.call('takeover',dict(handle=second['handle'],generation=2))
  now[0]=131;asyncio.run_coroutine_threadsafe(self.service._expire(first['handle']),self.loop).result(3)
  state=self.call('status',dict(handle=second['handle']));self.assertEqual((state['control'],state['generation']),('self',3))
  with self.assertRaises(BrowserHostError) as expired:self.call('disconnect',dict(handle=first['handle'],generation=2))
  self.assertEqual(expired.exception.status,410)
  self.assertTrue(self.call('disconnect',dict(handle=second['handle'],generation=3))['released'])
 def test_renew_interval_and_png_and_coordinate_limits(self):
  now=[100.0];self.service.clock=lambda:now[0];a=self.call('open',{'session_id':'s'});h=a['handle']
  self.call('renew',dict(handle=h,generation=1))
  with self.assertRaises(BrowserHostError) as e:self.call('renew',dict(handle=h,generation=1))
  self.assertEqual(e.exception.status,400)
  with self.assertRaises(BrowserHostError) as e:self.call('input',dict(handle=h,generation=1,kind='click',x=4,y=0))
  self.assertEqual(e.exception.status,400)
  async def invalid():return b'\x89PNG\r\n\x1a\n'+b'X'*40
  self.engine.screenshot=invalid
  with self.assertRaises(BrowserHostError) as e:self.call('frame',dict(handle=h,generation=1))
  self.assertEqual(e.exception.status,503)
 def test_cancelled_agent_effect_marks_authority_unknown(self):
  _,obs=asyncio.run_coroutine_threadsafe(self.service.agent_call(principal='p',profile='q',session_id='s',reference=self.ref,operation='screenshot',payload={}),self.loop).result(3)
  entered=threading.Event()
  async def blocked(key):entered.set();await asyncio.Event().wait()
  self.engine.key=blocked
  future=asyncio.run_coroutine_threadsafe(self.service.agent_call(principal='p',profile='q',session_id='s',reference=self.ref,operation='key',payload={'key':'A','observation_id':obs['observation_id']}),self.loop)
  self.assertTrue(entered.wait(2));future.cancel()
  async def status():
   for _ in range(100):
    state=await self.authority.query()
    if state['status']=='unknown':return state
    await asyncio.sleep(.001)
   raise AssertionError('unknown not latched')
  self.assertEqual(asyncio.run_coroutine_threadsafe(status(),self.loop).result(3)['status'],'unknown')
  with self.assertRaises(BrowserHostError) as e:self.call('open',{'session_id':'s'})
  self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
 def test_sync_owner_loop_call_fails_and_shutdown_uses_callback(self):
  async def invoke():
   with self.assertRaises(BrowserHostError) as e:self.service.call('context',{'session_id':'s'},self.identity)
   return e.exception.code
  self.assertEqual(asyncio.run_coroutine_threadsafe(invoke(),self.loop).result(3),'BROWSER_UNAVAILABLE')
  self.assertIsNone(asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop).result(3))
  self.assertEqual(self.closed,['closed']);self.assertEqual(self.engine.calls,[])

 def test_timeout_retains_unknown_after_effect_finishes(self):
  entered=threading.Event();finished=threading.Event();waiter=asyncio.Event()
  async def slow(key):
   entered.set();await waiter.wait();finished.set()
  self.engine.key=slow;self.service.timeout=.08
  token=lambda n:'opaque:'+format(n,'032x')
  ref=dict(customer_domain=token(31),identity=token(32),profile_ref=token(33),runtime_instance=token(34),generation=1,control_owner=token(32))
  engine=Engine();auth=AtomicSessionAuthority(ref,engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  bound=BoundBrowserSession(engine,auth,ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  asyncio.run_coroutine_threadsafe(self.service.register(principal='other',profile='scope',session_id='other-session',reference=ref,bound=bound,authority=auth,viewport={'width':4,'height':3},close_callback=lambda:None),self.loop).result(3)
  other={'authenticated':True,'principal':'other','profile':'scope'}
  unaffected=self.call('open',{'session_id':'other-session'},other)
  a=self.call('open',{'session_id':'s'});owned=self.call('takeover',dict(handle=a['handle'],generation=1))
  with self.assertRaises(BrowserHostError) as timeout:
   self.call('input',dict(handle=a['handle'],generation=owned['generation'],kind='key',key='x'))
  self.assertTrue(entered.is_set());self.assertEqual(timeout.exception.code,'BROWSER_UNKNOWN')
  self.loop.call_soon_threadsafe(waiter.set);self.assertTrue(finished.wait(2))
  self.service.timeout=3
  self.assertEqual(self.call('status',dict(handle=a['handle']))['status'],'unknown')
  self.assertEqual(self.call('status',dict(handle=unaffected['handle']),other)['status'],'confirmed')
  self.assertEqual(self.call('context',{'session_id':'s'})['availability'],'paused')
  with self.assertRaises(BrowserHostError) as again:self.call('input',dict(handle=a['handle'],generation=owned['generation'],kind='key',key='x'))
  self.assertEqual(again.exception.code,'BROWSER_UNKNOWN')
 def test_registration_rejects_mismatched_engine_and_current_reference(self):
  other=Engine();bad=BoundBrowserSession(other,self.authority,self.ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  task=self.service.register(principal='p2',profile='q',session_id='s',reference=self.ref,bound=bad,authority=self.authority,viewport={'width':4,'height':3},close_callback=lambda:None)
  with self.assertRaises(ValueError):asyncio.run_coroutine_threadsafe(task,self.loop).result(3)
  self.assertEqual(self.call('context',{'session_id':'s'},{'authenticated':True,'principal':'p2','profile':'q'})['availability'],'unconfigured')
 def test_denied_authentication_and_untrusted_fields(self):
  with self.assertRaises(BrowserHostError) as err:self.service.call('open',{'session_id':'s'},{'authenticated':False,'principal':'p','profile':'q'})
  self.assertEqual((err.exception.status,err.exception.code),(401,'AUTH_REQUIRED'))
  for extra in ('actor','reference','path','url'):
   with self.subTest(extra=extra),self.assertRaises(BrowserHostError) as err:self.call('open',{'session_id':'s',extra:'forged'})
   self.assertEqual(err.exception.status,400)
  self.assertEqual(self.engine.calls,[])

 def test_revoked_immediately_before_effect_returns_denied_and_no_input(self):
  a=self.call('open',{'session_id':'s'});owned=self.call('takeover',dict(handle=a['handle'],generation=1));calls=[]
  def expiring(**kw):calls.append(1);return len(calls)<3
  self.service.authorizer=expiring
  with self.assertRaises(BrowserHostError) as e:self.call('input',dict(handle=a['handle'],generation=owned['generation'],kind='key',key='x'))
  self.assertEqual((e.exception.status,e.exception.code),(403,'BROWSER_DENIED'));self.assertEqual(self.engine.calls,[])
  self.service.authorizer=lambda **kw:True
  self.assertEqual(self.call('status',{'handle':a['handle']})['status'],'unknown')
 def test_isolated_scope_and_full_frame_validation(self):
  token=lambda n:'opaque:'+format(n,'032x')
  ref=dict(customer_domain=token(21),identity=token(22),profile_ref=token(23),runtime_instance=token(24),generation=1,control_owner=token(22))
  engine=Engine();auth=AtomicSessionAuthority(ref,engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  bound=BoundBrowserSession(engine,auth,ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  asyncio.run_coroutine_threadsafe(self.service.register(principal='p2',profile='q2',session_id='s2',reference=ref,bound=bound,authority=auth,viewport={'width':4,'height':3},close_callback=lambda:None),self.loop).result(3)
  other={'authenticated':True,'principal':'p2','profile':'q2'};handle=self.call('open',{'session_id':'s2'},other)['handle']
  with self.assertRaises(BrowserHostError) as e:self.call('status',{'handle':handle})
  self.assertEqual(e.exception.status,403)
  frame=self.call('frame',dict(handle=handle,generation=1),other)
  self.assertEqual(frame['frame']['mime'],'image/png');self.assertEqual(engine.calls[0][1],self.thread.ident)
  async def oversized():return png(4,3)+b'x'*(4*1024*1024)
  engine.screenshot=oversized
  with self.assertRaises(BrowserHostError) as e:self.call('frame',dict(handle=handle,generation=1),other)
  self.assertEqual(e.exception.code,'BROWSER_UNAVAILABLE')

 def test_agent_navigation_uses_same_authority_and_ownership(self):
  async def go(ref):return await self.service.agent_call(principal='p',profile='q',session_id='s',reference=ref,operation='navigate',payload={'url':'https://fixture.invalid'})
  result,receipt=asyncio.run_coroutine_threadsafe(go(self.ref),self.loop).result(3)
  self.assertEqual(result['outcome'],'success')
  self.assertEqual((receipt['operation'],receipt['confirmed']),('navigate',True))
  self.assertEqual(self.engine.calls,[('frame',self.thread.ident),('navigate',self.thread.ident,'https://fixture.invalid'),('frame',self.thread.ident)])
  handle=self.call('open',{'session_id':'s'})['handle'];current=self.call('takeover',dict(handle=handle,generation=1))
  ref=asyncio.run_coroutine_threadsafe(self.authority.query(),self.loop).result(3)['session']
  with self.assertRaises(BrowserHostError) as e:asyncio.run_coroutine_threadsafe(go(ref),self.loop).result(3)
  self.assertEqual(e.exception.status,403);self.assertEqual(len(self.engine.calls),3)
  self.assertEqual(current['generation'],2)

 def test_handle_navigate_respects_ownership_handoff_and_validation(self):
  a=self.call('open',{'session_id':'s'});b=self.call('open',{'session_id':'s'})
  # Agent ownership allows handle navigate at current generation
  nav1=self.call('navigate',{'handle':a['handle'],'generation':1,'url':'https://example.test/one'})
  self.assertEqual((nav1['generation'],nav1['control'],nav1['status']),(1,'agent','confirmed'))
  # Invalid URL schemes / whitespace fail closed
  for bad_url in ('javascript:alert(1)','file:///etc/passwd',' http://example.test','https://'):
   with self.subTest(bad_url=bad_url),self.assertRaises(BrowserHostError) as err:
    self.call('navigate',{'handle':a['handle'],'generation':1,'url':bad_url})
   self.assertEqual(err.exception.code,'BROWSER_BAD_REQUEST')
  # Handoff pause blocks handle navigate while under agent control
  hoff=self.call('handoff_request',{'session_id':'s','reason':'login','target_url':'https://example.test/login'})
  with self.assertRaises(BrowserHostError) as paused:
   self.call('navigate',{'handle':a['handle'],'generation':1,'url':'https://example.test/two'})
  self.assertEqual(paused.exception.code,'HANDOFF_REQUIRED')
  self.call('handoff_cancel',{'session_id':'s','handoff_id':hoff['handoff_id']})
  # Takeover by handle a allows a to navigate and denies b
  owned=self.call('takeover',{'handle':a['handle'],'generation':1})
  nav2=self.call('navigate',{'handle':a['handle'],'generation':owned['generation'],'url':'https://example.test/three'})
  self.assertEqual((nav2['generation'],nav2['control']),(2,'self'))
  with self.assertRaises(BrowserHostError) as denied:
   self.call('navigate',{'handle':b['handle'],'generation':owned['generation'],'url':'https://example.test/four'})
  self.assertEqual(denied.exception.code,'BROWSER_DENIED')
  self.assertEqual([c for c in self.engine.calls if c[0]=='navigate'],[('navigate',self.thread.ident,'https://example.test/one'),('navigate',self.thread.ident,'https://example.test/three')])
 def test_changed_engine_binding_is_latched_unknown(self):
  handle=self.call('open',{'session_id':'s'})['handle'];self.bound.engine=Engine()
  with self.assertRaises(BrowserHostError) as e:self.call('frame',dict(handle=handle,generation=1))
  self.assertEqual(e.exception.code,'BROWSER_UNKNOWN');self.assertEqual(self.engine.calls,[])
  self.bound.engine=self.authority.engine
  self.assertEqual(self.call('status',{'handle':handle})['status'],'unknown')

 def test_lifecycle_failure_is_not_retried_or_forced(self):
  calls=[]
  def failed():calls.append('close');raise RuntimeError('partial cleanup')
  self.service._bindings[('p','q','s')]['close']=failed
  with self.assertRaises(BrowserHostError) as e:asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop).result(3)
  self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
  with self.assertRaises(BrowserHostError) as repeated:asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop).result(3)
  self.assertEqual(repeated.exception.code,'BROWSER_UNKNOWN')
  self.assertEqual(calls,['close']);self.assertEqual(self.engine.calls,[])

 def test_trusted_reconcile_rebinds_same_engine_and_retires_old_handles(self):
  old=self.call('open',{'session_id':'s'});owned=self.call('takeover',dict(handle=old['handle'],generation=1));self.engine.fail=True
  with self.assertRaises(BrowserHostError):self.call('input',dict(handle=old['handle'],generation=owned['generation'],kind='click',x=1,y=1))
  prior=asyncio.run_coroutine_threadsafe(self.authority.query(),self.loop).result(3)['session']
  confirmed=dict(prior,generation=prior['generation']+1,control_owner=prior['identity'])
  authority=AtomicSessionAuthority(confirmed,self.engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  bound=BoundBrowserSession(self.engine,authority,confirmed,cb.validate_cb_operational_request,cb.validate_cb_result)
  observed={'resolved':True};verifier_calls=[]
  def independent_observation(**facts):
   verifier_calls.append(facts)
   with self.assertRaises(TypeError):facts['old_reference']['generation']=999
   with self.assertRaises(TypeError):facts['proposed_reference']['generation']=999
   return observed['resolved'] and facts['engine'] is self.engine and facts['old_authority'] is self.authority and facts['new_authority'] is authority
  self.service.reconcile_verifier=independent_observation
  asyncio.run_coroutine_threadsafe(self.service.reconcile(principal='p',profile='q',session_id='s',reference=confirmed,bound=bound,authority=authority),self.loop).result(3)
  self.assertEqual(len(verifier_calls),1);self.assertEqual(verifier_calls[0]['scope'],('p','q','s'))
  self.assertEqual(dict(verifier_calls[0]['old_reference']),prior);self.assertEqual(dict(verifier_calls[0]['proposed_reference']),confirmed)
  with self.assertRaises(BrowserHostError) as expired:self.call('status',{'handle':old['handle']})
  self.assertEqual(expired.exception.status,410)
  fresh=self.call('open',{'session_id':'s'});self.assertEqual((fresh['generation'],fresh['control'],fresh['status']),(3,'agent','confirmed'))
  self.assertEqual(self.closed,[])

 def test_expiry_during_authority_wait_never_reaches_effect(self):
  now=[100.0];self.service.clock=lambda:now[0]
  handle=self.call('open',{'session_id':'s'})['handle'];original=self.authority.query
  started=threading.Event();gate=asyncio.Event()
  async def delayed():started.set();await gate.wait();return await original()
  self.authority.query=delayed
  with ThreadPoolExecutor(max_workers=1) as pool:
   task=pool.submit(self.call,'frame',dict(handle=handle,generation=1))
   self.assertTrue(started.wait(2));now[0]=131;self.loop.call_soon_threadsafe(gate.set)
   with self.assertRaises(BrowserHostError) as e:task.result(3)
   self.assertEqual((e.exception.status,e.exception.code),(410,'BROWSER_HANDLE_EXPIRED'))
  self.assertEqual(self.engine.calls,[])

 def test_revoked_expiry_does_not_transition_authority(self):
  now=[100.0];self.service.clock=lambda:now[0]
  h=self.call('open',{'session_id':'s'})['handle'];self.call('takeover',dict(handle=h,generation=1))
  self.allowed=False;now[0]=131
  asyncio.run_coroutine_threadsafe(self.service._expire(h),self.loop).result(3)
  state=asyncio.run_coroutine_threadsafe(self.authority.query(),self.loop).result(3)
  self.assertEqual((state['session']['generation'],state['status']),(2,'confirmed'))
  self.allowed=True
  self.assertEqual(self.call('context',{'session_id':'s'})['availability'],'paused')

 def test_frame_expiring_during_capture_releases_no_bytes(self):
  now=[100.0];self.service.clock=lambda:now[0];h=self.call('open',{'session_id':'s'})['handle']
  async def slow():now[0]=131.0;return png(4,3)
  self.engine.screenshot=slow
  with self.assertRaises(BrowserHostError) as e:self.call('frame',dict(handle=h,generation=1))
  self.assertEqual((e.exception.status,e.exception.code),(410,'BROWSER_HANDLE_EXPIRED'))
 def test_frame_expiring_during_encoding_releases_no_bytes(self):
  from unittest.mock import patch
  now=[100.0];self.service.clock=lambda:now[0];h=self.call('open',{'session_id':'s'})['handle'];encode=base64.b64encode
  def delayed(value):now[0]=131.0;return encode(value)
  with patch('adapters.browser_runtime.host.base64.b64encode',side_effect=delayed):
   with self.assertRaises(BrowserHostError) as e:self.call('frame',dict(handle=h,generation=1))
  self.assertEqual(e.exception.code,'BROWSER_HANDLE_EXPIRED')
 def test_reconcile_requires_literal_independent_positive_and_preserves_handles(self):
  old=self.call('open',{'session_id':'s'});owned=self.call('takeover',dict(handle=old['handle'],generation=1));self.engine.fail=True
  with self.assertRaises(BrowserHostError):self.call('input',dict(handle=old['handle'],generation=owned['generation'],kind='click',x=1,y=1))
  prior=asyncio.run_coroutine_threadsafe(self.authority.query(),self.loop).result(3)['session'];ref=dict(prior,generation=3,control_owner=prior['identity'])
  authority=AtomicSessionAuthority(ref,self.engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  bound=BoundBrowserSession(self.engine,authority,ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  def attempt():return asyncio.run_coroutine_threadsafe(self.service.reconcile(principal='p',profile='q',session_id='s',reference=ref,bound=bound,authority=authority),self.loop).result(3)
  def broken(**kw):raise RuntimeError('unverified')
  for verifier in (None,lambda **kw:False,lambda **kw:1,lambda **kw:None,broken):
   self.service.reconcile_verifier=verifier
   with self.assertRaises(BrowserHostError) as e:attempt()
   self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
   self.assertIn(old['handle'],self.service._handles)
   self.assertIs(self.service._bindings[('p','q','s')]['authority'],self.authority)
   self.assertEqual(self.call('status',{'handle':old['handle']})['status'],'unknown')
 def test_unknown_close_return_is_persistent_and_handles_retained(self):
  h=self.call('open',{'session_id':'s'})['handle'];calls=[]
  def unknown():calls.append(1);return {'outcome':'unknown'}
  self.service._bindings[('p','q','s')]['close']=unknown
  for _ in range(2):
   with self.assertRaises(BrowserHostError) as e:asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop).result(3)
   self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
  self.assertEqual(calls,[1]);self.assertIn(h,self.service._handles);self.assertEqual(self.engine.calls,[])
 def test_unknown_close_false_or_unverifiable_remains_unknown(self):
  # One separate service per value, sharing only the already-owned loop.
  for value in (False,True,{'outcome':'success'}):
   service=BrowserHostService(self.loop,lambda **kw:True);engine=Engine()
   authority=AtomicSessionAuthority(self.ref,engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
   bound=BoundBrowserSession(engine,authority,self.ref,cb.validate_cb_operational_request,cb.validate_cb_result);calls=[]
   asyncio.run_coroutine_threadsafe(service.register(principal='p',profile='q',session_id='s',reference=self.ref,bound=bound,authority=authority,viewport={'width':4,'height':3},close_callback=lambda v=value:(calls.append(1),v)[1]),self.loop).result(3)
   for _ in range(2):
    with self.assertRaises(BrowserHostError):asyncio.run_coroutine_threadsafe(service.shutdown(),self.loop).result(3)
   self.assertEqual(calls,[1]);self.assertEqual(engine.calls,[])
 def test_concurrent_shutdown_cancellation_never_retries_close(self):
  entered=threading.Event();release=asyncio.Event();calls=[];h=self.call('open',{'session_id':'s'})['handle']
  async def slow():calls.append(1);entered.set();await release.wait()
  self.service._bindings[('p','q','s')]['close']=slow
  first=asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop);self.assertTrue(entered.wait(2))
  second=asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop);first.cancel()
  async def observe_cancel():
   for _ in range(500):
    if self.service._shutdown_cancelled:return
    await asyncio.sleep(.001)
   raise AssertionError('shutdown cancellation not observed')
  asyncio.run_coroutine_threadsafe(observe_cancel(),self.loop).result(3)
  self.loop.call_soon_threadsafe(release.set)
  with self.assertRaises(BrowserHostError) as e:second.result(3)
  self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
  with self.assertRaises(BrowserHostError):asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop).result(3)
  self.assertEqual(calls,[1]);self.assertIn(h,self.service._handles)

 def test_reconcile_cancel_wrong_scope_and_engine_leave_old_state(self):
  old=self.call('open',{'session_id':'s'});owned=self.call('takeover',dict(handle=old['handle'],generation=1));self.engine.fail=True
  with self.assertRaises(BrowserHostError):self.call('input',dict(handle=old['handle'],generation=owned['generation'],kind='click',x=1,y=1))
  prior=asyncio.run_coroutine_threadsafe(self.authority.query(),self.loop).result(3)['session'];ref=dict(prior,generation=3,control_owner=prior['identity'])
  authority=AtomicSessionAuthority(ref,self.engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  bound=BoundBrowserSession(self.engine,authority,ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  calls=[]
  def unexpected(**kw):calls.append(1);return True
  self.service.reconcile_verifier=unexpected
  with self.assertRaises(BrowserHostError):asyncio.run_coroutine_threadsafe(self.service.reconcile(principal='other',profile='q',session_id='s',reference=ref,bound=bound,authority=authority),self.loop).result(3)
  other=Engine();wrong_authority=AtomicSessionAuthority(ref,other,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  wrong_bound=BoundBrowserSession(other,wrong_authority,ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  with self.assertRaises(ValueError):asyncio.run_coroutine_threadsafe(self.service.reconcile(principal='p',profile='q',session_id='s',reference=ref,bound=wrong_bound,authority=wrong_authority),self.loop).result(3)
  self.assertEqual(calls,[])
  entered=threading.Event();wait=asyncio.Event()
  async def interrupted(**kw):entered.set();await wait.wait();return True
  self.service.reconcile_verifier=interrupted
  future=asyncio.run_coroutine_threadsafe(self.service.reconcile(principal='p',profile='q',session_id='s',reference=ref,bound=bound,authority=authority),self.loop)
  self.assertTrue(entered.wait(2));future.cancel()
  async def check():
   for _ in range(500):
    if self.service._bindings[('p','q','s')]['uncertain'].is_set():return
    await asyncio.sleep(.001)
   raise AssertionError('cancel did not latch')
  asyncio.run_coroutine_threadsafe(check(),self.loop).result(3)
  self.assertIn(old['handle'],self.service._handles);self.assertIs(self.service._bindings[('p','q','s')]['authority'],self.authority)
  self.assertEqual(self.call('status',{'handle':old['handle']})['status'],'unknown')

 def test_reconcile_rechecks_binding_and_authority_after_verifier(self):
  old=self.call('open',{'session_id':'s'});owned=self.call('takeover',dict(handle=old['handle'],generation=1));self.engine.fail=True
  with self.assertRaises(BrowserHostError):self.call('input',dict(handle=old['handle'],generation=owned['generation'],kind='click',x=1,y=1))
  prior=asyncio.run_coroutine_threadsafe(self.authority.query(),self.loop).result(3)['session'];ref=dict(prior,generation=3,control_owner=prior['identity'])
  authority=AtomicSessionAuthority(ref,self.engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  bound=BoundBrowserSession(self.engine,authority,ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  def changed_engine(**facts):authority.engine=Engine();return True
  self.service.reconcile_verifier=changed_engine
  with self.assertRaises(BrowserHostError) as e:asyncio.run_coroutine_threadsafe(self.service.reconcile(principal='p',profile='q',session_id='s',reference=ref,bound=bound,authority=authority),self.loop).result(3)
  self.assertEqual(e.exception.code,'BROWSER_UNKNOWN');self.assertIn(old['handle'],self.service._handles)
  self.assertIs(self.service._bindings[('p','q','s')]['authority'],self.authority)
  authority.engine=self.engine
  def revoked(**facts):self.allowed=False;return True
  self.service.reconcile_verifier=revoked
  with self.assertRaises(BrowserHostError) as e:asyncio.run_coroutine_threadsafe(self.service.reconcile(principal='p',profile='q',session_id='s',reference=ref,bound=bound,authority=authority),self.loop).result(3)
  self.assertEqual(e.exception.code,'BROWSER_DENIED');self.allowed=True
  self.assertIn(old['handle'],self.service._handles);self.assertEqual(self.call('status',{'handle':old['handle']})['status'],'unknown')

 def test_concurrent_unknown_close_shares_one_callback_and_retains_handles(self):
  entered=threading.Event();release=asyncio.Event();calls=[];h=self.call('open',{'session_id':'s'})['handle']
  async def unknown():calls.append(1);entered.set();await release.wait();return {'outcome':'unknown'}
  self.service._bindings[('p','q','s')]['close']=unknown
  first=asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop);self.assertTrue(entered.wait(2))
  second=asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop);self.loop.call_soon_threadsafe(release.set)
  for result in (first,second):
   with self.assertRaises(BrowserHostError) as e:result.result(3)
   self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
  self.assertEqual(calls,[1]);self.assertIn(h,self.service._handles)
 def test_cancelled_close_callback_remains_unknown_and_is_not_retried(self):
  calls=[];h=self.call('open',{'session_id':'s'})['handle']
  async def cancelled():calls.append(1);raise asyncio.CancelledError()
  self.service._bindings[('p','q','s')]['close']=cancelled
  for _ in range(2):
   with self.assertRaises(BrowserHostError) as e:asyncio.run_coroutine_threadsafe(self.service.shutdown(),self.loop).result(3)
   self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
  self.assertEqual(calls,[1]);self.assertIn(h,self.service._handles)

 def test_timeout_during_verification_cannot_clear_new_uncertainty(self):
  old=self.call('open',{'session_id':'s'});owned=self.call('takeover',dict(handle=old['handle'],generation=1));self.engine.fail=True
  with self.assertRaises(BrowserHostError):self.call('input',dict(handle=old['handle'],generation=owned['generation'],kind='click',x=1,y=1))
  prior=asyncio.run_coroutine_threadsafe(self.authority.query(),self.loop).result(3)['session'];ref=dict(prior,generation=3,control_owner=prior['identity'])
  authority=AtomicSessionAuthority(ref,self.engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
  bound=BoundBrowserSession(self.engine,authority,ref,cb.validate_cb_operational_request,cb.validate_cb_result)
  entered=threading.Event();release=asyncio.Event()
  async def verifier(**facts):entered.set();await release.wait();return True
  self.service.reconcile_verifier=verifier
  future=asyncio.run_coroutine_threadsafe(self.service.reconcile(principal='p',profile='q',session_id='s',reference=ref,bound=bound,authority=authority),self.loop)
  self.assertTrue(entered.wait(2));self.service.timeout=.05
  with self.assertRaises(BrowserHostError) as timed:self.call('status',{'handle':old['handle']})
  self.assertEqual(timed.exception.code,'BROWSER_UNKNOWN')
  self.loop.call_soon_threadsafe(release.set)
  with self.assertRaises(BrowserHostError) as rejected:future.result(3)
  self.assertEqual(rejected.exception.code,'BROWSER_UNKNOWN');self.service.timeout=3
  self.assertIn(old['handle'],self.service._handles);self.assertIs(self.service._bindings[('p','q','s')]['authority'],self.authority)
  self.assertEqual(self.call('status',{'handle':old['handle']})['status'],'unknown')

 def test_completed_shutdown_cancel_before_waiter_resumes_stays_unknown(self):
  async def scenario():
   calls=[];waiter=None
   def close():
    calls.append('close')
    self.loop.call_soon(waiter.cancel)
   self.service._bindings[('p','q','s')]['close']=close
   waiter=self.loop.create_task(self.service.shutdown())
   with self.assertRaises(asyncio.CancelledError):await waiter
   self.assertTrue(self.service._shutdown_task.done())
   self.assertIsNone(self.service._shutdown_task.exception())
   self.assertTrue(self.service._shutdown_cancelled)
   self.assertTrue(self.service._uncertain.is_set())
   for _ in range(2):
    with self.assertRaises(BrowserHostError) as e:await self.service.shutdown()
    self.assertEqual(e.exception.code,'BROWSER_UNKNOWN')
   self.assertEqual(calls,['close'])
  asyncio.run_coroutine_threadsafe(scenario(),self.loop).result(3)
