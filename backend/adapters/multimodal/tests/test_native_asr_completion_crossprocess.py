import base64, copy, hashlib, io, json, multiprocessing, os, sqlite3, subprocess, sys, tempfile, threading, unittest, wave
from datetime import datetime,timedelta,timezone
from pathlib import Path
from adapters.capability_contracts import MaterialRef
from adapters.multimodal.production import MMJobStore, MaterialRegistry
from adapters.multimodal.service import processing_binding
from adapters.secretary_school.broker import MaterialSourceClient
from core.tests.test_material_authority import KEY,event,material
from core.tests.test_processing_authority import ProcessingInputs


def owner_process(root,pipe):
 from assisthub_core.server import CoreServer
 from adapters.secretary_school.turn_auth import TurnVerifier
 from assisthub_core.enterprise_auth.grants import Grant,FencedAuthorityPort,AuthoritySnapshot
 root=Path(root);now=[1800000000.0];core=CoreServer(root/'db',root/'blobs',root/'w',host_socket_path=root/'h',material_turn_verifier=TurnVerifier(KEY,owner='owner',chat='chat',clock=lambda:now[0]))
 from adapters.secretary_school.core_runtime import configure_asr_completion_host
 configure_asr_completion_host(core,dict(broker_socket=str(root/'b'),asr_completion=dict(mm_root=str(root/'data'),mm_control_root=str(root/'control'))),material_enabled=True)
 bindings=core.services.native_enterprise_bindings
 from deploy.mimi_cli.enterprise_service import bind_enterprise
 bind_enterprise(core.services,bindings.session_context)
 # Exact current public factory composition: Core+Broker share the sole Store
 # owner; the MM producer stays a separate process and sends real held FDs.
 from adapters.secretary_school.turn_auth import TurnSigner
 from adapters.secretary_school.runtime import SchoolBroker
 from adapters.secretary_school.broker import BrokerServer
 from adapters.secretary_school.delegated_completion import DelegatedCompletion
 from adapters.multimodal import guard_port
 verifier=TurnVerifier(KEY,owner='owner',chat='chat',clock=lambda:now[0])
 signer=TurnSigner(KEY,owner='owner',chat='chat',clock=lambda:now[0])
 broker=SchoolBroker(None,verifier,provider_env={},spool_dir=str(root),material_host_socket=root/'h',native_signer=signer)
 completion=core.services.asr_completion
 assert completion.jobs is None and completion.broker is None # PORT336 never opens the MM store
 def delegated_factory(preparations):
  return DelegatedCompletion(school_uid=os.geteuid(),mm_root=root/'data',mm_control_root=root/'control',
      preparations=preparations,core=completion,guard_api=guard_port)
 server=BrokerServer(root/'b',broker,school_uid=os.geteuid(),core_uid=os.geteuid(),delegated_factory=delegated_factory)
 barrier=threading.Event(); armed={'on':False,'fired':False};extra_targets=[];metrics={'delegated_calls':0,'view_checks':0,'commit_revokes':0}
 original=completion.call_delegated
 def held_delegated(request,*,view,check,completion_lookup):
  metrics['delegated_calls']+=1
  def checked_view():
   metrics['view_checks']+=1
   result=check()
   if armed.get('revoke_archive') and core.store.conn.in_transaction:
    if core.store.conn.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0]:
     armed['revoke_archive']=False;metrics['commit_revokes']+=1
     current=authority.current()
     authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in current.grants if not(g.object_kind=='enterprise_meetings' and g.object_id=='asr_archive_commit'))))
   # Observe the actual uncommitted receipt, not a fake call-count barrier.
   if armed['on'] and not armed['fired'] and core.store.conn.in_transaction:
    count=core.store.conn.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0]
    if count:
     armed['fired']=True;pipe.send(('barrier',os.getpid()))
     if not barrier.wait(12):raise TimeoutError('fixture precommit barrier timeout')
   return result
  result=original(request,view=view,check=checked_view,completion_lookup=completion_lookup)
  if armed.get('after'):
   assert not core.store.conn.in_transaction
   pipe.send(('after_commit',os.getpid()))
   if not barrier.wait(12):raise TimeoutError('fixture after-commit barrier timeout')
  return result
 completion.call_delegated=held_delegated
 core.start();server.start();pipe.send(('ready',os.getpid()))
 try:
  while True:
   command=pipe.recv()
   if command=='stop':break
   if command=='arm':armed['on']=True;pipe.send('armed');continue
   if command=='arm-after':armed['after']=True;pipe.send('armed');continue
   if command=='disarm-after':armed['after']=False;continue
   if command=='remove-write':
    current=authority.current();authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in current.grants if not (g.object_kind=='transcript' and g.action=='write'))));pipe.send('removed');continue
   if command=='metrics':pipe.send(dict(metrics));continue
   if command=='revoke-archive-at-commit':armed['revoke_archive']=True;pipe.send('armed');continue
   if command=='remove-archive':
    current=authority.current();authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in current.grants if not(g.object_kind=='enterprise_meetings' and g.object_id=='asr_archive_commit'))));pipe.send('removed');continue
   if command=='restore-archive':
    current=authority.current()
    grant=Grant('customer','owner','owner','enterprise_meetings','asr_archive_commit','execute',datetime.now(timezone.utc)+timedelta(hours=1),False)
    authority.replace(AuthoritySnapshot('owner',True,current.grants+(grant,)));pipe.send('restored');continue
   if command=='change-principal':
    current=authority.current();authority.replace(AuthoritySnapshot('different-principal',True,current.grants));pipe.send('changed');continue
   if command=='release':barrier.set();continue
   if command[0]=='clock':
    now[0]=command[1]
    assert broker.verifier.clock()==core.services.material_authority.verifier.clock()==now[0]
    pipe.send('clocked');continue
   if command[0]=='add-target':
    extra_targets.append(command[1]);current=authority.current()
    extra=tuple(Grant('customer','owner','owner','transcript',command[1],a,datetime.now(timezone.utc)+timedelta(hours=1),False) for a in ('read','write'))
    authority.replace(AuthoritySnapshot('owner',True,current.grants+extra));pipe.send('added');continue
   if command[0]=='bind':
    grant=Grant('customer','owner','owner','transcript','meeting','write',datetime.now(timezone.utc)+timedelta(hours=1),False)
    grants=(grant,Grant('customer','owner','owner','enterprise','context','read',datetime.now(timezone.utc)+timedelta(hours=1),False),
            Grant('customer','owner','owner','transcript','meeting','read',datetime.now(timezone.utc)+timedelta(hours=1),False))
    if len(command)>2 and command[2]:grants+=(Grant('customer','owner','owner','transcript','other','write',datetime.now(timezone.utc)+timedelta(hours=1),False),)
    grants+=tuple(Grant('customer','owner','owner','transcript',target,action,datetime.now(timezone.utc)+timedelta(hours=1),False) for target in extra_targets for action in ('read','write'))
    grants+=tuple(Grant('customer','owner','owner','enterprise_meetings',op,'execute',datetime.now(timezone.utc)+timedelta(hours=1),False) for op in ('asr_archive_commit','load_transcript','save_transcript'))
    authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants),core.notification_fence)
    bindings.register(command[1],customer='customer',principal='owner',session='session',generation=command[3] if len(command)>3 else 1,role='owner',authority=authority)
    pipe.send('bound')
 finally:server.stop();core.stop();pipe.close()

class CrossProcess(ProcessingInputs,unittest.TestCase):
 def test_unconfigured_owner_route_fails_closed(self):
  from assisthub_core.core_protocol import CoreClient,CoreError
  from assisthub_core.server import CoreServer
  from adapters.secretary_school.core_runtime import configure_asr_completion_host
  with tempfile.TemporaryDirectory(prefix='u279-') as d:
   root=Path(d).resolve();core=CoreServer(root/'db',root/'blobs',root/'w',host_socket_path=root/'h',service_scopes={});core.start()
   try:
    self.assertIsNone(configure_asr_completion_host(core,{},material_enabled=False))
    with self.assertRaises(CoreError) as missing:CoreClient(root/'h').call('asr_archive_commit',dict(handle='a'*64,transcript_id='meeting',expected_revision=0))
    self.assertEqual(missing.exception.code,'SERVICE_UNAVAILABLE')
    with self.assertRaises(CoreError) as public:CoreClient(root/'w').call('asr_archive_commit',dict(handle='a'*64,transcript_id='meeting',expected_revision=0))
    self.assertEqual(public.exception.code,'SERVICE_REJECTED')
    with self.assertRaises(ValueError):configure_asr_completion_host(core,dict(asr_completion={'mm_root':'/x'}),material_enabled=True)
   finally:core.stop()
 def test_factory_to_core_commit(self):self.run_case('ok')
 def test_archive_permission_missing_before_core_view(self):self.run_case('archive-missing')
 def test_archive_permission_revoked_retains_accepted_receipt(self):self.run_case('archive-revoked')
 def test_archive_permission_revoke_at_real_commit(self):self.run_case('archive-commit-revoke')
 def test_current_identity_change_denies_archive_effect(self):self.run_case('identity-changed')
 def test_unapproved_target_never_commits(self):self.run_case('unbound')
 def test_changed_target_denies_before_provider(self):self.run_case('swapped')
 def test_native_gateway_existing_target_to_installed_mcp(self):self.run_case('gateway')
 def test_gateway_unconfirmed_has_no_effect(self):self.run_case('gateway-unconfirmed')
 def test_gateway_current_permission_denied(self):self.run_case('gateway-no-write')
 def test_gateway_target_changes_after_approval(self):self.run_case('gateway-conflict')
 def test_gateway_unknown_reapproval_same_attempt(self):self.run_case('gateway-unknown')
 def test_gateway_real_mm_crash_reapproval_no_second_post(self):self.run_case('gateway-crash')
 def test_gateway_new_meeting_confirmed(self):self.run_case('gateway-new')
 def test_gateway_new_meeting_unconfirmed(self):self.run_case('gateway-new-unconfirmed')
 def test_gateway_bare_asr_never_commits(self):self.run_case('gateway-bare')
 def test_gateway_eof_before_approval_denies(self):self.run_case('gateway-eof')
 def test_gateway_approval_expiry_denies(self):self.run_case('gateway-expiry')
 def test_installed_stdio_factory_to_core_commit(self):self.run_case('installed')
 def test_async_filetrans_factory_to_core_commit(self):self.run_case('async')
 def test_reject_out_of_original_bounds(self):self.run_case('bounds')
 def test_unknown_is_not_committed_or_resent(self):self.run_case('unknown')
 def test_expired_source_and_processing_deny_without_post(self):self.run_case('expired')
 def test_processing_revoke_waits_for_real_commit(self):self.run_case('race')
 def test_lost_response_replays_after_commit(self):self.run_case('lost')
 def test_core_dies_after_commit_returns_unknown(self):self.run_case('corelost')
 def test_new_source_reapproval_after_core_restart(self):self.run_case('corerestart')
 def test_reapproval_after_precommit_core_restart(self):self.run_case('prestart')
 def test_core_dies_before_commit_rolls_back(self):self.run_case('corepre')
 def gateway_case(self,root,data,control,source,core_pipe,scenario):
  import asyncio, importlib.util, socket, types
  from unittest.mock import patch
  from assisthub_core.core_protocol import CoreClient
  from deploy.mimi_cli.payload import payload
  from adapters.multimodal.production import MaterialRegistry
  app_root=root/'install';paths=payload(app_root,'synthetic')
  for path,content in paths.items():path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(content)
  app=app_root/'app'
  import deploy.mimi_cli.payload as payload_module
  import importlib
  pm=importlib.import_module('deploy.mimi_cli.payload')
  print('PAYLOAD_SOURCE',pm.__file__,flush=True)
  repo=Path(pm.__file__).resolve().parents[2]
  expected=repo/'adapters/multimodal/mcp_server.py'
  self.assertEqual((app/'adapters/multimodal/mcp_server.py').read_bytes(),expected.read_bytes())
  print('INSTALLED_MCP_MATCH',True,flush=True)
  registry=MaterialRegistry(data,'owner',recovery_guard=MMJobStore(data,control_root=control).guard)
  source_event=event()
  if source is not None:source.close()
  core=CoreClient(root/'h')
  # A current enterprise binding and an existing user-visible transcript are
  # produced via the real owner UDS after the native material source is opened.
  registry_material=material()
  fakedir=root/'native-fake';fakedir.mkdir(mode=0o700)
  trace=root/'posts';(fakedir/'fake308.py').write_text("""import os,json,httpx
from pathlib import Path
from adapters.multimodal.production import MMJobStore,MonthlyBudget,BUDGET_REF
from adapters.multimodal.providers.bailian import BailianBinding,BailianClient
def load():
 c=json.loads(Path(os.environ['ASSISTHUB_MULTIMODAL_HOST']).read_text());j=MMJobStore(c['blob_root'],control_root=c['mm_control_root'])
 def send(request):
  with Path(os.environ['TRACE308']).open('a') as out:out.write('POST\\n')
  Path(os.environ['TEST308_PID']).write_text(str(os.getpid()))
  if os.environ.get('TEST308_HOLD')=='1':
   import time
   end=time.monotonic()+20
   while not Path(os.environ['TEST308_RELEASE']).exists():
    if time.monotonic()>end:raise TimeoutError('fixture release missing')
    time.sleep(.01)
  if os.environ.get('TEST308_UNKNOWN')=='1':raise httpx.ReadTimeout('synthetic response lost')
  return httpx.Response(200,json={'transcripts':[{'text':'synthetic','sentences':[{'text':'synthetic','begin_time':0,'end_time':1000}]}],'usage':{'audio_seconds':1}})
 b=BailianBinding(provider='bailian',region='ap-southeast-1',workspace_id='synthetic-workspace',openai_base_url='https://dashscope-intl.aliyuncs.com/compatible-mode/v1',dashscope_base_url='https://dashscope-intl.aliyuncs.com',allowed_model_ids=('qwen3-asr-flash',),credential_ref='synthetic-credential',data_policy=('audio',),budget_ref=BUDGET_REF)
 secret=lambda ref:dict(key='synthetic-key',provider='bailian',region='ap-southeast-1',workspace_id='synthetic-workspace')
 return dict(binding=b,client=BailianClient(b,httpx.MockTransport(send),secret,MonthlyBudget(c['blob_root'],recovery_guard=j.guard)))
""")
  config=root/'host.json';config.write_text(json.dumps(dict(owner='owner',chat='chat',blob_root=str(data),mm_control_root=str(control),profile_ref='secretary-school',host_ref='synthetic-native-host',processing_authority_broker=str(root/'b'),material_authority_required=True,material_authority_broker=str(root/'b'),asr_completion_socket=str(root/'h'),free_quota_only_confirmed=False)));config.chmod(0o640)
  env=dict(ASSISTHUB_MULTIMODAL_HOST=str(config),ASSISTHUB_CAPABILITY_HOST_FACTORY='fake308:load',TRACE308=str(trace),PYTHONPATH=os.pathsep.join((str(fakedir),str(app/'core'),str(app))),PYTHONDONTWRITEBYTECODE='1',PATH=os.environ['PATH'],TEST308_UNKNOWN='1' if scenario=='gateway-unknown' else '0',TEST308_HOLD='1' if scenario in ('gateway-conflict','gateway-new','gateway-crash') else '0',TEST308_RELEASE=str(root/'release'),TEST308_PID=str(root/'mm-pid'))
  cfg=types.ModuleType('hermes_cli.config');cfg.load_config_readonly=lambda:dict(mcp_servers={'multimodal':{'env':env}})
  identity=types.ModuleType('gateway.session_identity');identity.identity_of=lambda source:types.SimpleNamespace(runtime_profile='school',transport_profile='school')
  gateway=types.ModuleType('gateway');gateway.__path__=[]
  slash_path=Path(__file__).resolve().parent/'support/slash_confirm.py'
  spec=importlib.util.spec_from_file_location('tools.slash_confirm',slash_path);slash=importlib.util.module_from_spec(spec);spec.loader.exec_module(slash)
  tools=types.ModuleType('tools');tools.slash_confirm=slash
  plugin_path=repo/'deploy/hermes/plugins/school_ingress/__init__.py'
  spec=importlib.util.spec_from_file_location('gateway308',plugin_path);plugin=importlib.util.module_from_spec(spec)
  import sys
  sys.modules[spec.name]=plugin;self.addCleanup(sys.modules.pop,spec.name,None);spec.loader.exec_module(plugin)
  self.addCleanup(plugin._events.clear);self.addCleanup(plugin._material_tasks.clear)
  def native(mid,text,paths=()):
   who=types.SimpleNamespace(user_id='owner',chat_id='chat',profile='school',message_id=mid,platform=types.SimpleNamespace(value='lark'))
   return types.SimpleNamespace(source=who,message_id=mid,text=text,internal=False,allow_gateway_control=True,media_urls=list(paths),media_types=['audio'] if paths else [])
  wav=root/'native.wav'
  import wave
  with wave.open(str(wav),'wb') as out:out.setnchannels(1);out.setsampwidth(2);out.setframerate(44100);out.writeframes(b'\0\0'*44101)
  initial=native('gateway-source','Transcribe this recording into the selected meeting',[str(wav)])
  selected=dict(source=initial.source,event_id=initial.message_id,text=initial.text,paths=(str(wav),),internal=False,control=True)
  config_values=dict(SCHOOL_OWNER_ID='owner',SCHOOL_CHAT_ID='chat',SCHOOL_BROKER_SOCKET=str(root/'b'))
  current=[dict(sender='owner',chat='chat',profile='secretary-school',event_id=initial.message_id)]
  with patch.dict(sys.modules,{'gateway':gateway,'gateway.session_identity':identity,'tools':tools,'hermes_cli.config':cfg}),patch.object(plugin,'binding',return_value=config_values),patch.object(plugin,'signer',return_value=self.signer),patch.object(plugin,'_native_profile',return_value='school'),patch.object(plugin,'_native_platform_allowed',return_value=True),patch.object(plugin,'_material_registry',return_value=registry),patch.object(plugin,'_multimodal_outbound_active',return_value=False),patch.object(plugin,'session_identity',side_effect=lambda:current[0]):
   self.assertIsNone(plugin.pre_gateway_dispatch(initial))
   lease=plugin.native_material_begin(initial,selected,native_lifecycle=lambda:True);self.assertIsNotNone(lease)
   core_pipe.send(('bind',lease.source.binding));self.assertTrue(core_pipe.poll(10));self.assertEqual(core_pipe.recv(),'bound')
   created=core.enterprise_meetings(lease.source.binding['selector'],'save_transcript',dict(transcript_id='meeting',expected_revision=0,segments=[dict(text='Previously selected meeting',start_ms=0,end_ms=10)]))
   self.assertEqual(created['payload']['revision'],1)
   ref=plugin._current_event()['materials'][0]
   choice=None if scenario=='gateway-bare' else (dict(mode='new') if scenario in ('gateway-new','gateway-new-unconfirmed') else dict(mode='existing',transcript_id='meeting'))
   tool_args=dict(material_ref=ref,options={})
   if choice is not None:tool_args['transcript_target']=choice
   prompt=plugin.pre_tool_call('mcp__multimodal__transcribe_audio',tool_args)
   self.assertEqual(prompt['action'],'block',prompt)
   if choice is not None:self.assertIn('新建会议转录' if choice['mode']=='new' else 'Previously selected meeting',prompt['message'])
   self.assertNotIn('expected_revision',prompt['message'])
   pending=next(iter(slash._pending.values()))
   wrong=native('gateway-wrong','school process wrong dispatch,resume,release')
   self.assertIsNone(plugin.pre_gateway_dispatch(wrong))
   self.assertIn('refused',asyncio.run(plugin.native_selection_dispatch(wrong,dict(source=wrong.source,event_id=wrong.message_id,text=wrong.text,paths=(),internal=False,control=True),native_lifecycle=lambda:True)).lower())
   self.assertFalse(trace.exists())
   if scenario in ('gateway-unconfirmed','gateway-new-unconfirmed'):
    if scenario=='gateway-new-unconfirmed':self.assertIsNone(pending['handler'].transcript_target)
    slash.clear(pending['handler'].key);pending['handler'].close()
    with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],0)
    return
   if scenario in ('gateway-eof','gateway-expiry'):
    if scenario=='gateway-eof':lease.source.close()
    else:
     import time
     pending['handler'].approval['expires']=int(time.time())-1
     self.assertTrue(pending['handler'].ended.wait(3))
    approved=native('gateway-eof-approve','school process '+pending['confirm_id']+' dispatch,resume,release')
    self.assertIsNone(plugin.pre_gateway_dispatch(approved))
    outcome=asyncio.run(plugin.native_selection_dispatch(approved,dict(source=approved.source,event_id=approved.message_id,text=approved.text,paths=(),internal=False,control=True),native_lifecycle=lambda:True))
    self.assertNotIn('"status": "ok"',outcome);self.assertFalse(trace.exists())
    with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],0)
    return
   if scenario=='gateway-no-write':
    core_pipe.send('remove-write');self.assertTrue(core_pipe.poll(10));self.assertEqual(core_pipe.recv(),'removed')
   reply=native('gateway-approve','school process '+pending['confirm_id']+' dispatch,resume,release')
   self.assertIsNone(plugin.pre_gateway_dispatch(reply))
   snapshot=dict(source=reply.source,event_id=reply.message_id,text=reply.text,paths=(),internal=False,control=True)
   if scenario=='gateway-crash':
    captured={}; real_run=subprocess.run
    def real_child(*pos,**kw):
     cmd=pos[0]
     if not (isinstance(cmd,list) and 'adapters.multimodal.mcp_server' in cmd):return real_run(*pos,**kw)
     proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=kw.get('text'),env=kw.get('env'),cwd=kw.get('cwd'))
     captured['child']=proc
     stdout,stderr=proc.communicate(input=kw.get('input'),timeout=kw.get('timeout'))
     return subprocess.CompletedProcess(cmd,proc.returncode,stdout,stderr)
    async def crash_during_send():
     task=asyncio.create_task(plugin.native_selection_dispatch(reply,snapshot,native_lifecycle=lambda:True))
     import time
     deadline=time.monotonic()+20
     while (not trace.exists() or not (root/'mm-pid').exists() or 'child' not in captured) and not task.done() and time.monotonic()<deadline:await asyncio.sleep(.02)
     self.assertTrue(trace.exists(),'actual fake POST not reached')
     child=captured['child'];self.assertIsNone(child.poll());self.assertEqual(int((root/'mm-pid').read_text()),child.pid)
     child.kill()
     return await task
    with patch.object(subprocess,'run',side_effect=real_child):outcome=asyncio.run(crash_during_send())
   elif scenario in ('gateway-conflict','gateway-new'):
    async def mutate_during_send():
     task=asyncio.create_task(plugin.native_selection_dispatch(reply,snapshot,native_lifecycle=lambda:True))
     import time
     deadline=time.monotonic()+15
     while not trace.exists() and not task.done() and time.monotonic()<deadline:await asyncio.sleep(.02)
     self.assertTrue(trace.exists(),'fake provider was not reached')
     if scenario=='gateway-conflict':
      current=core.enterprise_meetings(lease.source.binding['selector'],'save_transcript',dict(transcript_id='meeting',expected_revision=1,segments=[dict(text='Changed by other editor',start_ms=0,end_ms=10)]))
      self.assertEqual(current['payload']['revision'],2)
     else:
      target=pending['handler'].transcript_target
      self.assertEqual(target['mode'],'new');self.assertTrue(target['transcript_id'].startswith('meeting:'))
      core_pipe.send(('add-target',target['transcript_id']));self.assertTrue(core_pipe.poll(10));self.assertEqual(core_pipe.recv(),'added')
     (root/'release').write_text('release')
     return await task
    outcome=asyncio.run(mutate_during_send())
   else:outcome=asyncio.run(plugin.native_selection_dispatch(reply,snapshot,native_lifecycle=lambda:True))
   value=json.loads(outcome)
   if scenario in ('gateway-unknown','gateway-crash'):
    if scenario=='gateway-unknown':
     self.assertEqual(value['capability_outcome'],'unknown',value);attempt=value['data']['capability_result']['job_ref']
    else:
     self.assertEqual(value['status'],'unknown',value);attempt=value['job_ref']
    self.assertEqual(trace.read_text().splitlines(),['POST'])
    fresh_event=native('gateway-recovery','Please resume the same meeting transcript',[str(wav)])
    fresh_snapshot=dict(source=fresh_event.source,event_id=fresh_event.message_id,text=fresh_event.text,paths=(str(wav),),internal=False,control=True)
    self.assertIsNone(plugin.pre_gateway_dispatch(fresh_event))
    fresh_lease=plugin.native_material_begin(fresh_event,fresh_snapshot,native_lifecycle=lambda:True);self.assertIsNotNone(fresh_lease)
    core_pipe.send(('bind',fresh_lease.source.binding,False,2));self.assertTrue(core_pipe.poll(10));self.assertEqual(core_pipe.recv(),'bound')
    current[0]=dict(sender='owner',chat='chat',profile='secretary-school',event_id=fresh_event.message_id)
    new_ref=plugin._current_event()['materials'][0]
    again=plugin.pre_tool_call('mcp__multimodal__transcribe_audio',dict(material_ref=new_ref,options=dict(job_ref=attempt),transcript_target=dict(mode='existing',transcript_id='meeting')))
    self.assertEqual(again['action'],'block',again)
    current_pending=next(iter(slash._pending.values()))
    approved=native('gateway-reapprove','school process '+current_pending['confirm_id']+' resume,release')
    self.assertIsNone(plugin.pre_gateway_dispatch(approved))
    snapshot=dict(source=approved.source,event_id=approved.message_id,text=approved.text,paths=(),internal=False,control=True)
    replay=json.loads(asyncio.run(plugin.native_selection_dispatch(approved,snapshot,native_lifecycle=lambda:True)))
    self.assertEqual(replay['capability_outcome'],'unknown',replay)
    self.assertEqual(trace.read_text().splitlines(),['POST'])
    with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],0)
    print('GATEWAY_UNKNOWN_REAPPROVAL_ONE_POST',flush=True);return
   if scenario=='gateway-bare':
    self.assertEqual(value['status'],'ok',value);self.assertEqual(trace.read_text().splitlines(),['POST'])
    with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],0)
    print('GATEWAY_BARE_NO_TRANSCRIPT',flush=True);return
   if scenario in ('gateway-no-write','gateway-conflict'):
    self.assertNotEqual(value['status'],'ok',value)
    if scenario=='gateway-conflict':self.assertIn('asr_transcript_revision_conflict',value['coverage_gaps'])
    with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],0)
    self.assertLessEqual(len(trace.read_text().splitlines()) if trace.exists() else 0,1)
    print('GATEWAY_NEGATIVE_OK',scenario,flush=True);return
   self.assertEqual(value['status'],'ok',value)
   selected_id=pending['handler'].transcript_target['transcript_id'] if scenario=='gateway-new' else 'meeting'
   self.assertEqual(value['transcript_id'],selected_id)
   self.assertNotIn('revision',value)
   from adapters.secretary_school.broker import MaterialSourceClient
   fresh=MaterialSourceClient(root/'b',self.signer,event(initial.message_id,initial.text),[ref]);self.addCleanup(fresh.close)
   core_pipe.send(('bind',fresh.binding,False,2));self.assertTrue(core_pipe.poll(10));self.assertEqual(core_pipe.recv(),'bound')
   reopened=core.enterprise_meetings(fresh.binding['selector'],'load_transcript',{'transcript_id':selected_id})['payload']
   self.assertEqual(reopened['revision'],1 if scenario=='gateway-new' else 2);self.assertEqual(reopened['segments'][0]['text'],'synthetic')
   fresh.close()
   self.assertEqual(trace.read_text().splitlines(),['POST'])
   self.assertNotIn('_native_extraction',outcome);self.assertNotIn('processing_ticket',outcome)
   print('GATEWAY_TARGET_INSTALLED_STDIO_COMMITTED',scenario,'revision',reopened['revision'],flush=True)

 def run_case(self,scenario):
  self.inputs()
  with tempfile.TemporaryDirectory(prefix='x279-') as tmp:
   root=Path(tmp).resolve();data=root/'data';control=root/'control';data.mkdir(mode=0o700);control.mkdir(mode=0o700)
   jobs=MMJobStore(data,control_root=control);epoch=jobs.guard.initialize_live()['store_epoch'];attempt='actual-attempt';jobs.guard.authorize_attempt(attempt)
   raw=io.BytesIO()
   rate,frames=(8000,480001) if scenario=='async' else (44100,44101)
   with wave.open(raw,'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(rate);w.writeframes(b'\0\0'*frames)
   raw=raw.getvalue();ref=dict(material(),sha256=hashlib.sha256(raw).hexdigest(),mime='audio/wav',original_name='fixture.wav')
   MaterialRegistry(data,'owner',recovery_guard=jobs.guard).register(MaterialRef.from_dict(ref),raw,category='audio')
   ctx=multiprocessing.get_context('spawn');processes=[]
   def launch(target):
    parent,child=ctx.Pipe();process=ctx.Process(target=target,args=(str(root),child));process.start();child.close();processes.append((process,parent));self.assertTrue(parent.poll(40),'child not ready; pid='+str(process.pid)+' exit='+str(process.exitcode));return parent,parent.recv()
   try:
    core_pipe,core_id=launch(owner_process)
    if scenario.startswith('gateway'):return self.gateway_case(root,data,control,None,core_pipe,scenario)
    source=MaterialSourceClient(root/'b',self.signer,event(),[ref]);self.addCleanup(source.close)
    core_pipe.send(('bind',source.binding,scenario in ('unbound','swapped')));self.assertTrue(core_pipe.poll(10));self.assertEqual(core_pipe.recv(),'bound')
    target=dict(mode='new',transcript_id='meeting',expected_revision=0)
    args=dict(material_ref=ref,options={} if scenario=='unbound' else {'_transcript_target':target});identity=dict(owner_ref='owner',chat_id='chat',profile_ref='secretary-school',host_ref='synthetic-native-host',task_ref=source.binding['task'],attempt_id=attempt)
    self.bound=processing_binding(identity,MaterialRef.from_dict(ref),'transcribe_audio',args,attempt,epoch)
    from assisthub_core.core_protocol import CoreClient
    grant=CoreClient(root/'h').material_authority('processing_begin',self.begin_args())
    handle=source.prepare_extraction(ref,grant['ticket'],self.bound)
    read=dict(binding=source.binding,material=ref,action='read',tool='transcribe_audio',arguments=args)
    def proof(who):return dict(handle=handle,preparation=dict(source_binding=source.binding,material=ref,processing_ticket=grant['ticket'],processing_binding=self.bound),read_envelope=self.signed(read,'material_read',event()),processing_envelope=self.begin_args(who=event(who,'Approve same processing'))['envelope'])
    config=root/'host.json';config.write_text(json.dumps(dict(owner='owner',chat='chat',blob_root=str(data),mm_control_root=str(control),profile_ref='secretary-school',host_ref='synthetic-native-host',processing_authority_broker=str(root/'b'),material_authority_required=True,material_authority_broker=str(root/'b'),asr_completion_socket=str(root/'h'),free_quota_only_confirmed=False)));config.chmod(0o640)
    trace=root/'posts';(root/'fake279.py').write_text("""import json,os,httpx\nfrom pathlib import Path\nfrom adapters.multimodal.production import MMJobStore,MonthlyBudget,BUDGET_REF\nfrom adapters.multimodal.providers.bailian import BailianBinding,BailianClient\nfrom adapters.multimodal.tests.bailian_fakes import FakeHTTP,reply,binding_values,secret_reader,accepted\nfrom adapters.multimodal.tests.test_filetrans import policy,CANARY_FIXTURE\ndef load():\n c=json.loads(Path(os.environ['ASSISTHUB_MULTIMODAL_HOST']).read_text());j=MMJobStore(c['blob_root'],control_root=c['mm_control_root'])\n if os.environ['TEST279_ASYNC']=='1':\n  fake=FakeHTTP(policy(),(200,b'',{}),accepted(),reply(CANARY_FIXTURE['poll']),reply(CANARY_FIXTURE['result']))\n else:\n  fake=FakeHTTP(httpx.ReadTimeout('synthetic lost response') if os.environ['TEST279_UNKNOWN']=='1' else reply({'transcripts':[{'text':'synthetic','sentences':[{'text':'synthetic','begin_time':0,'end_time':int(os.environ['TEST279_END'])}]}],'usage':{'audio_seconds':1}}))\n def before(request):\n  if request.method=='POST' and (os.environ['TEST279_ASYNC']!='1' or request.url.path.endswith('/transcription')):\n   with Path(os.environ['TRACE279']).open('a') as out:out.write('POST\\n')\n fake.before_send=before\n vals=dict(data_policy=('audio',),budget_ref=BUDGET_REF)\n if os.environ['TEST279_ASYNC']=='1':vals.update(region='cn-beijing',workspace_id=None,openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1',dashscope_base_url='https://dashscope.aliyuncs.com')\n b=BailianBinding(**binding_values(**vals))\n reader=(lambda ref:dict(key='synthetic-key',provider='bailian',region='cn-beijing',workspace_id=None)) if os.environ['TEST279_ASYNC']=='1' else secret_reader\n return dict(binding=b,client=BailianClient(b,fake.transport,reader,MonthlyBudget(c['blob_root'],recovery_guard=j.guard)))\n""")
    app=None
    if scenario=='installed':
     from deploy.mimi_cli.payload import payload
     install=root/'install';files=payload(install,'synthetic')
     for path,content in files.items():path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(content)
     app=install/'app'
     (root/'fake279.py').write_text("""import os,json,httpx
from pathlib import Path
from adapters.multimodal.production import MMJobStore,MonthlyBudget,BUDGET_REF
from adapters.multimodal.providers.bailian import BailianBinding,BailianClient
def load():
 import adapters.multimodal.mcp_server as m
 Path(os.environ['TEST279_ORIGIN']).write_text(m.__file__)
 c=json.loads(Path(os.environ['ASSISTHUB_MULTIMODAL_HOST']).read_text());j=MMJobStore(c['blob_root'],control_root=c['mm_control_root'])
 def send(request):
  with Path(os.environ['TRACE279']).open('a') as out:out.write('POST\\n')
  return httpx.Response(200,json={'transcripts':[{'text':'synthetic','sentences':[{'text':'synthetic','begin_time':0,'end_time':1000}]}],'usage':{'audio_seconds':1}})
 b=BailianBinding(provider='bailian',region='ap-southeast-1',workspace_id='synthetic-workspace',openai_base_url='https://dashscope-intl.aliyuncs.com/compatible-mode/v1',dashscope_base_url='https://dashscope-intl.aliyuncs.com',allowed_model_ids=('qwen3-asr-flash',),credential_ref='synthetic-credential',data_policy=('audio',),budget_ref=BUDGET_REF)
 secret=lambda ref:dict(key='synthetic-key',provider='bailian',region='ap-southeast-1',workspace_id='synthetic-workspace')
 return dict(binding=b,client=BailianClient(b,httpx.MockTransport(send),secret,MonthlyBudget(c['blob_root'],recovery_guard=j.guard)))
""")
    env=dict(os.environ,ASSISTHUB_MULTIMODAL_HOST=str(config),ASSISTHUB_CAPABILITY_HOST_FACTORY='fake279:load',TRACE279=str(trace),TEST279_UNKNOWN='1' if scenario=='unknown' else '0',TEST279_ASYNC='1' if scenario=='async' else '0',TEST279_END='1001' if scenario=='bounds' else '1000',PYTHONPATH=str(root)+os.pathsep+os.environ['PYTHONPATH'],PYTHONDONTWRITEBYTECODE='1')
    if app is not None:
     env['PYTHONPATH']=os.pathsep.join((str(root),str(app/'core'),str(app)))
     env['TEST279_ORIGIN']=str(root/'origin')
    def invoke(packet,revision=0,input_args=None,transcript_id='meeting'):
     request=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name='transcribe_audio',arguments=dict(input_args or args,_native_extraction=packet,_native_completion=dict(transcript_id=transcript_id,expected_revision=revision))))
     producer=subprocess.Popen([sys.executable,'-B','-c',"import faulthandler,runpy;faulthandler.dump_traceback_later(8,repeat=True);runpy.run_module('adapters.multimodal.mcp_server',run_name='__main__')"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env,cwd=root)
     self.assertNotEqual(producer.pid,processes[-1][0].pid,'MM producer must be independent of Core/Broker owner')
     try:
      stdout,stderr=producer.communicate(json.dumps(request)+'\n',timeout=55)
     except subprocess.TimeoutExpired:
      producer.kill();stdout,stderr=producer.communicate(timeout=5)
      print('MM_TIMEOUT_DIAGNOSTIC',stdout,stderr,flush=True);raise
     proc=subprocess.CompletedProcess(producer.args,producer.returncode,stdout,stderr)
     self.assertEqual(proc.returncode,0,proc.stderr);response=json.loads(proc.stdout);self.assertNotIn('error',response);return json.loads(response['result']['content'][0]['text'])
    if scenario in ('archive-missing','archive-revoked','archive-commit-revoke','identity-changed'):
     def control(command):
      core_pipe.send(command);self.assertTrue(core_pipe.poll(10));return core_pipe.recv()
     if scenario=='archive-revoked':
      accepted_result=invoke(proof('accepted-before-revoke'));self.assertEqual(accepted_result['status'],'ok',accepted_result)
     baseline_count=1 if scenario=='archive-revoked' else 0
     if scenario=='identity-changed':self.assertEqual(control('change-principal'),'changed')
     elif scenario=='archive-commit-revoke':self.assertEqual(control('revoke-archive-at-commit'),'armed')
     else:self.assertEqual(control('remove-archive'),'removed')
     before=control('metrics')
     denied=invoke(proof('denied-current-meeting-permission'))
     self.assertNotEqual(denied['status'],'ok',denied)
     after=control('metrics')
     self.assertEqual(after['delegated_calls'],before['delegated_calls']+1,'denial must come from actual delegated Core entry')
     if scenario=='archive-commit-revoke':self.assertEqual(after['commit_revokes'],1)
     else:self.assertEqual(after['view_checks'],before['view_checks'],'denied Core adapter must not consume archive view')
     with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:
      self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],baseline_count)
      self.assertEqual(db.execute('SELECT count(*) FROM enterprise_transcript_revisions').fetchone()[0],baseline_count)
     saved=jobs.load(attempt);self.assertIsNotNone(saved)
     self.assertEqual((saved[0].state,saved[1]['phase']),('succeeded','archived'))
     self.assertEqual(trace.read_text().splitlines(),['POST'])
     if scenario!='identity-changed':
      self.assertEqual(control('restore-archive'),'restored')
      recovered=invoke(proof('explicit-permission-recovery'))
      self.assertEqual(recovered['status'],'ok',recovered)
      self.assertEqual(recovered['data']['capability_result']['data']['transcript_receipt']['outcome'],'replayed' if baseline_count else 'saved')
      self.assertEqual(trace.read_text().splitlines(),['POST'])
      with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],1)
     source.close();print('PORT336_PERMISSION_CASE_OK',scenario,flush=True);return
    if scenario in ('unbound','swapped'):
     result=invoke(proof('unbound-approval'),transcript_id='other')
     with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:
      count=db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0]
     self.assertNotEqual(result['status'],'ok',result)
     self.assertEqual(count,0);self.assertFalse(trace.exists())
     source.close();return
    if scenario=='expired':
     packet=proof('expiry-approval')
     core_pipe.send(('clock',1800001000.0));self.assertTrue(core_pipe.poll(5));self.assertEqual(core_pipe.recv(),'clocked')
     result=invoke(packet);self.assertNotEqual(result['status'],'ok',result);self.assertFalse(trace.exists())
     with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:
      self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],0)
     print('EXPIRED_NATIVE_NO_PROVIDER_NO_RECEIPT',flush=True)
     source.close();return
    if scenario in ('lost','corelost','corepre','corerestart','prestart'):
     core_pipe.send('arm' if scenario in ('corepre','prestart') else 'arm-after');self.assertTrue(core_pipe.poll(5));self.assertEqual(core_pipe.recv(),'armed')
     packet=proof('lost-approval')
     request=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name='transcribe_audio',arguments=dict(args,_native_extraction=packet,_native_completion=dict(transcript_id='meeting',expected_revision=0))))
     child=subprocess.Popen([sys.executable,'-B','-c',"import faulthandler,runpy;faulthandler.dump_traceback_later(8,repeat=True);runpy.run_module('adapters.multimodal.mcp_server',run_name='__main__')"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env,cwd=root)
     def cleanup_child():
      if child.poll() is None:child.kill()
      child.communicate(timeout=5)
     self.addCleanup(cleanup_child)
     child.stdin.write(json.dumps(request)+'\n');child.stdin.close();child.stdin=None
     if not core_pipe.poll(55):
      if child.poll() is None:child.kill()
      output,errors=child.communicate(timeout=5)
      self.fail('commit barrier not reached; child='+str(child.returncode)+' output='+output+' stderr='+errors)
     self.assertEqual(core_pipe.recv()[0],'barrier' if scenario in ('corepre','prestart') else 'after_commit')
     with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:
      expected=0 if scenario in ('corepre','prestart') else 1
      self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],expected)
      self.assertEqual(db.execute('SELECT count(*) FROM enterprise_transcript_revisions').fetchone()[0],expected)
     if scenario in ('corelost','corepre','corerestart','prestart'):
      core_worker=processes[0][0]
      self.assertTrue(core_worker.is_alive());core_worker.kill();core_worker.join(10)
      self.assertEqual(core_worker.exitcode,-9)
      output,errors=child.communicate(timeout=20);self.assertEqual(child.returncode,0,errors)
      response=json.loads(output);value=json.loads(response['result']['content'][0]['text'])
      self.assertEqual(value['capability_outcome'],'unknown',value)
      self.assertEqual(value['data']['capability_result']['job_ref'],attempt)
      self.assertEqual(trace.read_text().splitlines(),['POST'])
      with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:
       self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],expected)
       self.assertEqual(db.execute('SELECT count(*) FROM enterprise_transcript_revisions').fetchone()[0],expected)
      print('CORE_KILLED_UNKNOWN_ONE_POST',scenario,flush=True)
      source.close()
      if scenario in ('corerestart','prestart'):
       # Killed RuntimeDirectory owner is confirmed dead; remove ONLY its
       # stale owned Broker socket before real owner restart. Keep DB/MM data.
       (root/'b').unlink()
       restart_pipe,_=launch(owner_process)
       fresh=MaterialSourceClient(root/'b',self.signer,event(),[ref]);self.addCleanup(fresh.close)
       restart_pipe.send(('bind',fresh.binding));self.assertTrue(restart_pipe.poll(10));self.assertEqual(restart_pipe.recv(),'bound')
       next_args=dict(material_ref=ref,options=dict(job_ref=attempt,_transcript_target=target))
       next_id=dict(owner_ref='owner',chat_id='chat',profile_ref='secretary-school',host_ref='synthetic-native-host',task_ref=fresh.binding['task'],attempt_id=attempt)
       next_binding=processing_binding(next_id,MaterialRef.from_dict(ref),'transcribe_audio',next_args,attempt,epoch)
       signed=self.begin_args(binding=next_binding,actions=['resume','release'],who=event('fresh-core','Approve same original attempt'))
       new_grant=CoreClient(root/'h').material_authority('processing_begin',signed)
       new_handle=fresh.prepare_extraction(ref,new_grant['ticket'],next_binding,action='resume')
       next_read=dict(binding=fresh.binding,material=ref,action='read',tool='transcribe_audio',arguments=next_args)
       new_proof=dict(handle=new_handle,preparation=dict(source_binding=fresh.binding,material=ref,processing_ticket=new_grant['ticket'],processing_binding=next_binding,action='resume'),read_envelope=self.signed(next_read,'material_read',event()),processing_envelope=self.begin_args(binding=next_binding,actions=['resume','release'],who=event('fresh-core-mcp','Approve same attempt release'))['envelope'])
       replay=invoke(new_proof,input_args=next_args)
       self.assertEqual(replay['status'],'ok',replay)
       self.assertEqual(replay['data']['capability_result']['data']['transcript_receipt']['outcome'],'saved' if scenario=='prestart' else 'replayed')
       with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:
        self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],1)
       self.assertEqual(trace.read_text().splitlines(),['POST'])
       wrong=copy.deepcopy(new_proof)
       wrong['preparation']['processing_binding']['principal']['host']='spoofed-host'
       self.assertNotEqual(invoke(wrong,input_args=next_args)['status'],'ok')
       disallowed=copy.deepcopy(new_proof)
       disallowed['read_envelope']=self.signed(next_read,'material_read',event())
       disallowed['processing_envelope']=self.begin_args(binding=next_binding,actions=['resume','release'],who=event('fresh-wrong-target','Approve same attempt'))['envelope']
       self.assertNotEqual(invoke(disallowed,input_args=next_args,transcript_id='other')['status'],'ok')
       self.assertEqual(trace.read_text().splitlines(),['POST'])
       fresh.close()
      return
     self.assertIsNone(child.poll());child.kill();child.communicate(timeout=5);self.assertEqual(child.returncode,-9)
     core_pipe.send('disarm-after');core_pipe.send('release')
     replay=invoke(proof('lost-reapproval'));self.assertEqual(replay['status'],'ok',replay)
     self.assertEqual(replay['data']['capability_result']['data']['transcript_receipt']['outcome'],'replayed')
     self.assertEqual(trace.read_text().splitlines(),['POST'])
     print('POSTCOMMIT_RESPONSE_LOSS_REPLAY_ONE_POST',flush=True)
     source.close();return
    if scenario=='race':
     core_pipe.send('arm');self.assertTrue(core_pipe.poll(5));self.assertEqual(core_pipe.recv(),'armed')
     packet=proof('race-approval')
     request=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name='transcribe_audio',arguments=dict(args,_native_extraction=packet,_native_completion=dict(transcript_id='meeting',expected_revision=0))))
     child=subprocess.Popen([sys.executable,'-B','-c',"import faulthandler,runpy;faulthandler.dump_traceback_later(8,repeat=True);runpy.run_module('adapters.multimodal.mcp_server',run_name='__main__')"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env,cwd=root)
     def cleanup_child():
      if child.poll() is None:child.kill()
      child.communicate(timeout=5)
     self.addCleanup(cleanup_child)
     child.stdin.write(json.dumps(request)+'\n');child.stdin.close();child.stdin=None
     self.assertTrue(core_pipe.poll(15),'commit barrier not reached');self.assertEqual(core_pipe.recv()[0],'barrier')
     done=threading.Event();state={}
     def revoke():
      try:
       payload=dict(ticket=grant['ticket'],binding=self.bound)
       credential=self.signer.issue(event('race-stop','/stop'),'processing_revoke',payload)
       state['result']=CoreClient(root/'h',timeout=12).material_authority('processing_revoke',dict(payload=payload,credential=credential))
      except Exception as exc:state['error']=repr(exc)
      finally:done.set()
     thread=threading.Thread(target=revoke);thread.start()
     try:self.assertFalse(done.wait(.25),'revoke crossed held commit fence')
     finally:core_pipe.send('release')
     output,errors=child.communicate(timeout=20);thread.join(15)
     self.assertFalse(thread.is_alive());self.assertNotIn('error',state);self.assertTrue(state['result']['revoked'])
     self.assertEqual(child.returncode,0,errors)
     with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:
      self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],1)
      self.assertEqual(db.execute('SELECT count(*) FROM enterprise_transcript_revisions').fetchone()[0],1)
     self.assertEqual(trace.read_text().splitlines(),['POST'])
     self.assertNotEqual(invoke(proof('race-after-stop'))['status'],'ok')
     print('REVOKE_WAITED_COMMIT_ONE_POST',flush=True)
     source.close();return
    first=invoke(proof('first-approval'));again=invoke(proof('repeat-approval'))
    if scenario in ('ok','async','installed'):
     self.assertEqual(first['status'],'ok',first);self.assertEqual(again['status'],'ok',again)
     self.assertEqual(first['data']['capability_result']['data']['transcript_receipt']['outcome'],'saved')
     self.assertEqual(again['data']['capability_result']['data']['transcript_receipt']['outcome'],'replayed')
     self.assertNotIn(handle,json.dumps(first));self.assertNotIn(grant['ticket'],json.dumps(first))
     conflict=invoke(proof('conflict-approval'),revision=1)
     self.assertNotEqual(conflict['status'],'ok',conflict)
     self.assertIn('native_completion_admission_required',conflict['coverage_gaps'])
     payload=dict(ticket=grant['ticket'],binding=self.bound)
     stop=self.signer.issue(event('stop-processing','/stop'),'processing_revoke',payload)
     self.assertTrue(CoreClient(root/'h').material_authority('processing_revoke',dict(payload=payload,credential=stop))['revoked'])
     self.assertNotEqual(invoke(proof('revoked-approval'))['status'],'ok')
    elif scenario=='bounds':
     self.assertEqual(first['capability_outcome'],'failed',first);self.assertIn('asr_audio_bounds_invalid',first['coverage_gaps'])
     self.assertEqual(again['capability_outcome'],'failed',again);self.assertIn('asr_audio_bounds_invalid',again['coverage_gaps'])
    else:
     self.assertEqual(first['capability_outcome'],'unknown',first);self.assertEqual(again['capability_outcome'],'unknown',again)
    self.assertEqual(trace.read_text().splitlines(),['POST'])
    if app is not None:self.assertTrue(Path((root/'origin').read_text()).resolve().is_relative_to(app.resolve()))
    from assisthub_core.core_protocol import CoreError
    with self.assertRaises(CoreError) as public:CoreClient(root/'w').call('asr_archive_commit',dict(handle=handle,transcript_id='meeting',expected_revision=0))
    self.assertEqual(public.exception.code,'SERVICE_REJECTED')
    with sqlite3.connect('file:'+str(root/'db')+'?mode=ro',uri=True) as db:
     expected=1 if scenario in ('ok','async','installed') else 0
     self.assertEqual(db.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],expected)
     self.assertEqual(db.execute('SELECT count(*) FROM enterprise_transcript_revisions').fetchone()[0],expected)
     if expected:
      row=db.execute('SELECT store_id,attempt_id,job_ref FROM enterprise_asr_transcript_receipts').fetchone()
      self.assertEqual(row,(jobs.guard._head()['store_id'],attempt,attempt))
    source.close();self.assertNotEqual(invoke(proof('post-eof'))['status'],'ok');self.assertEqual(trace.read_text().splitlines(),['POST'])
    print('CROSS_PROCESS_CASE_OK',scenario,'Core+Broker owner',core_id,'independent MM producer',flush=True)
   finally:
    for process,pipe in reversed(processes):
     if process.is_alive():pipe.send('stop')
     process.join(10)
     if process.is_alive():process.terminate();process.join(5)
     self.assertFalse(process.is_alive());pipe.close()
if __name__=='__main__':unittest.main(defaultTest='CrossProcess',verbosity=2)
