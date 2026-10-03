import concurrent.futures
import importlib
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('feishu_ui_delivery'),'U3 delivery module missing')
        self.ui=importlib.import_module('feishu_ui_delivery')
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name).resolve()/'ui.json'
        self.store=self.ui.UiStore(self.path,clock=lambda:100)
        self.turn=self.ui.TrustedTurn('app','default','chat','user','session','turn','root')
        self.actor=self.turn
        self.card=self.store.create_choice(self.turn,[{'id':'a','label':'接着查'},{'id':'b','label':'先这样'}],message_id='remote')

    def test_first_duplicate_and_competing_buttons_consume_once(self):
        first=self.store.accept(self.card,1,'a',self.actor)
        again=self.store.accept(self.card,1,'b',self.actor)
        self.assertEqual(first['status'],'accepted')
        self.assertEqual(again['status'],'duplicate')
        self.assertEqual(first['event_id'],again['event_id'])
        self.assertEqual(self.store.claim(first['event_id'])['label'],'接着查')
        self.assertIsNone(self.store.claim(first['event_id']))

    def test_concurrent_clicks_and_text_are_mutually_exclusive(self):
        def select(i):
            fresh=self.ui.UiStore(self.path,clock=lambda:100)
            return fresh.accept(self.card,1,'a' if i%2 else 'b',self.actor)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            statuses=[x['status'] for x in pool.map(select,range(8))]
        self.assertEqual(statuses.count('accepted'),1)
        self.assertEqual(self.store.text_replied(self.actor),[])

    def test_text_closes_only_same_user_session_choices(self):
        other=self.ui.TrustedTurn('app','default','chat2','user','session2','turn2','root2')
        other_card=self.store.create_choice(other,[{'id':'x','label':'接着查'}],message_id='other')
        self.assertEqual(self.store.text_replied(self.actor),[self.card])
        self.assertEqual(self.store.accept(self.card,1,'a',self.actor)['status'],'duplicate')
        self.assertEqual(self.store.accept(other_card,1,'x',other)['status'],'accepted')

    def test_cross_profile_user_chat_session_revision_and_unknown_button_rejected(self):
        import dataclasses
        for key in ('app','profile','chat','user','session'):
            bad=dataclasses.replace(self.actor,**{key:'other'})
            self.assertEqual(self.store.accept(self.card,1,'a',bad)['status'],'rejected')
        self.assertEqual(self.store.accept(self.card,2,'a',self.actor)['status'],'rejected')
        self.assertEqual(self.store.accept(self.card,1,'bad',self.actor)['status'],'rejected')
        self.assertEqual(self.store.accept(self.card,1,'a',self.actor)['status'],'accepted')

    def test_persist_failure_before_accept_does_not_consume(self):
        def fail(path,data):raise OSError('disk full')
        bad=self.ui.UiStore(self.path,clock=lambda:100,writer=fail)
        with self.assertRaises(OSError):bad.accept(self.card,1,'a',self.actor)
        self.assertEqual(self.store.accept(self.card,1,'a',self.actor)['status'],'accepted')

    def test_restart_replay_never_reprocesses_claimed_event_and_requires_reconciliation(self):
        first=self.store.accept(self.card,1,'a',self.actor)
        event=self.store.claim(first['event_id'])
        restarted=self.ui.UiStore(self.path,clock=lambda:101)
        self.assertIsNone(restarted.claim(first['event_id']))
        self.assertEqual(restarted.accept(self.card,1,'a',self.actor)['status'],'duplicate')
        self.assertEqual(restarted.event_status(first['event_id']),'dispatching')
        restarted.settle(first['event_id'],'processed')
        self.assertEqual(restarted.event_status(first['event_id']),'processed')
        self.assertEqual(event['event_id'],first['event_id'])

    def test_unclaimed_durable_acceptance_survives_restart(self):
        first=self.store.accept(self.card,1,'a',self.actor)
        restart=self.ui.UiStore(self.path,clock=lambda:101)
        self.assertEqual(restart.claim(first['event_id'])['label'],'接着查')

    def test_namespace_and_nonchoice_clicks_never_enter_button_path(self):
        for value in ({'namespace':'approval'}, {'namespace':'assisthub.ui.v1','source_url':'x'}, {'namespace':'assisthub.ui.v1','card_id':self.card,'revision':1,'button_id':'a','label':'/restart'}):
            self.assertIsNone(self.ui.callback_value(value))
        self.assertEqual(self.ui.callback_value({'namespace':'assisthub.ui.v1','card_id':self.card,'revision':1,'button_id':'a'})['button_id'],'a')

    def test_mode_denies_empty_targets_dm_other_profiles_and_defaults_legacy(self):
        self.assertFalse(self.ui.mode_enabled(self.turn,'group',{}))
        for kind,env in [('dm',{'HERMES_FEISHU_UI_MODE':'test','HERMES_FEISHU_UI_TEST_CHAT_IDS':'chat'}),('group',{'HERMES_FEISHU_UI_MODE':'test'}),('group',{'HERMES_FEISHU_UI_MODE':'test','HERMES_FEISHU_UI_TEST_CHAT_IDS':'other'})]:
            self.assertFalse(self.ui.mode_enabled(self.turn,kind,env))
        self.assertTrue(self.ui.mode_enabled(self.turn,'group',{'HERMES_FEISHU_UI_MODE':'test','HERMES_FEISHU_UI_TEST_CHAT_IDS':'chat'}))
        import dataclasses
        self.assertFalse(self.ui.mode_enabled(dataclasses.replace(self.turn,profile='school'),'group',{'HERMES_FEISHU_UI_MODE':'enabled'}))

    def test_same_turn_different_tail_cannot_allocate_second_result(self):
        first=self.store.begin_delivery(self.turn,'first')
        with self.assertRaises(ValueError):self.store.begin_delivery(self.turn,'second')
        self.assertEqual(self.store.begin_delivery(self.turn,'first')['uuid'],first['uuid'])
        progress=self.store.begin_delivery(self.turn,'steps',slot='progress')
        self.assertNotEqual(first['uuid'],progress['uuid'])
        with self.assertRaises(ValueError):self.store.begin_delivery(self.turn,'changed',slot='progress')

    def test_129_dual_slot_turns_preserve_early_unknown_and_replay_fences(self):
        from dataclasses import replace
        first=replace(self.turn,turn='capacity-0')
        for i in range(129):
            turn=replace(self.turn,turn='capacity-'+str(i))
            for slot in ('progress','result'):
                try:self.store.begin_delivery(turn,slot,slot=slot)
                except ValueError as exc:self.fail(f'turn {i+1} {slot} rejected: {exc}')
                self.store.delivery_state(turn,slot,'unknown' if slot=='result' else 'delivered',slot=slot)
        restart=self.ui.UiStore(self.path)
        self.assertEqual(restart.peek_delivery(first)['status'],'unknown')
        self.assertEqual(restart.peek_delivery(first,'progress')['status'],'delivered')
        self.assertFalse(restart.delivery_claim(first,'result','result','attempting','pending'))
        with self.assertRaises(ValueError):restart.begin_delivery(first,'different')
        self.assertEqual(len(json.loads(self.path.read_text())['deliveries']),258)

    def test_inactive_choices_beyond_256_preserve_accepted_unknown_event(self):
        from dataclasses import replace
        eid=self.store.accept(self.card,1,'a',self.actor)['event_id']
        self.store.claim(eid);self.store.settle(eid,'unknown')
        before=json.loads(self.path.read_text())
        for i in range(257):
            turn=replace(self.turn,turn='inactive-'+str(i))
            try:self.store.create_choice(turn,[{'id':'go','label':'接着查'}],active=False)
            except ValueError as exc:self.fail(f'inactive choice {i+1} rejected: {exc}')
        after=json.loads(self.path.read_text())
        self.assertEqual(len(after['cards']),258)
        self.assertEqual(after['cards'][self.card],before['cards'][self.card])
        self.assertEqual(after['events'],before['events'])
        restart=self.ui.UiStore(self.path,clock=lambda:100)
        self.assertEqual(restart.accept(self.card,1,'b',self.actor)['status'],'duplicate')
        self.assertIsNone(restart.claim(eid))

    def test_delivery_unknown_requires_readback_no_new_attempt_or_fallback(self):
        self.assertEqual(self.store.begin_delivery(self.turn,'digest')['status'],'pending')
        self.store.delivery_state(self.turn,'digest','unknown')
        self.assertEqual(self.store.begin_delivery(self.turn,'digest')['status'],'unknown')
        self.store.delivery_state(self.turn,'digest','delivered',message_id='m')
        self.assertEqual(self.store.begin_delivery(self.turn,'digest')['message_id'],'m')
        raw=self.path.read_text()
        self.assertNotIn('conclusion',raw)
        self.assertNotIn('source_url',raw)

    def choice_snapshot(self):
        from feishu_result_cards import validate_result,render_result
        wire=render_result(validate_result({'conclusion':'私有合成事实','groups':[],'buttons':[{'id':'a','label':'接着查','kind':'primary'},{'id':'b','label':'先这样','kind':'secondary'}]}),capabilities={'card_id':self.card,'revision':1})
        payload=json.dumps(wire,ensure_ascii=False)
        self.store.save_choice_wire(self.card,self.turn,payload)
        fingerprint=self.ui.digest(['interactive',payload]);self.store.begin_delivery(self.turn,fingerprint)
        self.store.delivery_state(self.turn,fingerprint,'delivered',message_id='remote')
        return wire,self.store._choice_wire_path(self.card)

    def test_choice_snapshot_is_private_exact_and_outside_dedup_journal(self):
        wire,path=self.choice_snapshot()
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.assertEqual(path.parent.stat().st_mode&0o777,0o700)
        self.assertNotIn('私有合成事实',self.path.read_text())
        self.assertEqual(self.ui.UiStore(self.path,clock=lambda:100).choice_wire(self.card),wire)

    def test_choice_snapshot_rejects_binding_payload_and_delivery_identity_changes(self):
        wire,path=self.choice_snapshot();original=path.read_bytes()
        changes={'turn':dict(self.ui.asdict(self.turn),user='other'),'card_id':'0'*32,'revision':2,'expires':999,'payload':json.dumps({'body':{'elements':[]}}),'payload_digest':'wrong'}
        for key,value in changes.items():
            with self.subTest(key=key):
                record=json.loads(original);record[key]=value;path.write_text(json.dumps(record))
                with self.assertRaises(ValueError):self.store.choice_wire(self.card)
                path.write_bytes(original)
        with self.store.transaction() as state:
            state['deliveries'][self.ui.digest([self.ui.NAMESPACE,self.ui.asdict(self.turn),'result'])]['payload_digest']='changed'
        with self.assertRaises(ValueError):self.store.choice_wire(self.card)
        with self.assertRaises(ValueError):self.store.save_choice_wire(self.card,self.turn,json.dumps(wire))

    def test_choice_snapshot_expiry_prunes_only_wire_and_keeps_unknown_event(self):
        from dataclasses import replace
        wire,path=self.choice_snapshot();eid=self.store.accept(self.card,1,'a',self.turn)['event_id']
        self.store.claim(eid);self.store.settle(eid,'unknown');before=self.path.read_bytes()
        self.store.clock=lambda:100+86401
        self.assertIsNone(self.store.choice_wire(self.card));self.assertEqual(self.path.read_bytes(),before)
        turn=replace(self.turn,turn='fresh')
        cid=self.store.create_choice(turn,[{'id':'a','label':'接着查'}],active=False)
        self.store.save_choice_wire(cid,turn,json.dumps(wire))
        self.assertFalse(path.exists());self.assertEqual(self.store.event_status(eid),'unknown')
        self.assertEqual(self.store.card(self.card)['state'],'selected');self.assertIsNone(self.store.claim(eid))

    def test_choice_snapshot_rejects_oversize_and_public_or_symlink_storage(self):
        from feishu_result_cards import CardLimitExceeded
        with self.assertRaises(CardLimitExceeded):self.store.save_choice_wire(self.card,self.turn,'x'*(self.ui.CHOICE_WIRE_BYTES+1))
        wire,path=self.choice_snapshot()
        path.chmod(0o644)
        with self.assertRaises(ValueError):self.store.choice_wire(self.card)
        path.chmod(0o600);original=path.read_bytes();path.unlink();elsewhere=path.parent/'private-original';elsewhere.write_bytes(original);path.symlink_to(elsewhere)
        with self.assertRaises(ValueError):self.store.choice_wire(self.card)

    def test_choice_snapshot_cleanup_isolates_each_bad_record_without_deleting_it(self):
        from dataclasses import replace
        wire,path=self.choice_snapshot();valid=path.read_bytes()
        cases=('bad_json','missing_expiry','not_dict','bad_expiry_type','public','symlink','unreadable')
        original_read=Path.read_text
        for index,case in enumerate(cases):
            with self.subTest(case=case):
                bad=path.parent/('%032x.json'%(index+1))
                if case=='bad_json':bad.write_text('{')
                elif case=='missing_expiry':
                    record=json.loads(valid);del record['expires'];bad.write_text(json.dumps(record))
                elif case=='not_dict':bad.write_text('[]')
                elif case=='bad_expiry_type':
                    record=json.loads(valid);record['expires']='expired';bad.write_text(json.dumps(record))
                elif case=='symlink':bad.symlink_to(path)
                else:bad.write_bytes(valid)
                if not bad.is_symlink():bad.chmod(0o644 if case=='public' else 0o600)
                before=bad.read_bytes()
                def unreadable(p,*a,**kw):
                    if p==bad:raise OSError('synthetic unreadable snapshot')
                    return original_read(p,*a,**kw)
                turn=replace(self.turn,turn='new-after-'+case)
                cid=self.store.create_choice(turn,[{'id':'a','label':'接着查'}],active=False)
                with patch.object(Path,'read_text',unreadable) if case=='unreadable' else patch.object(Path,'read_text',original_read):
                    self.store.save_choice_wire(cid,turn,json.dumps(wire))
                self.assertEqual(bad.read_bytes(),before)
                self.assertTrue(self.store._choice_wire_path(cid).exists())
                bad.unlink()

class RecoveryTests(unittest.TestCase):
    setUp=DeliveryTests.setUp
    def accepted(self):
        return self.store.accept(self.card,1,'a',self.actor)['event_id']

    def test_dead_claim_before_native_admission_can_resume_once(self):
        self.assertTrue(hasattr(self.store,'reconcile_event'),'native reconciliation missing')
        eid=self.accepted();self.store.claim(eid,owner_pid=99999999)
        self.assertEqual(self.store.reconcile_event(eid,lambda sid,owner:False),'accepted')
        self.assertIsNotNone(self.store.claim(eid))
        self.assertIsNone(self.store.claim(eid))

    def test_native_receipt_recovery_does_not_inject_twice(self):
        self.assertTrue(hasattr(self.store,'native_prepared'),'native admission fence missing')
        eid=self.accepted();self.store.claim(eid,owner_pid=99999999)
        self.store.native_prepared(eid,'sid','input-owner')
        self.assertEqual(self.store.reconcile_event(eid,lambda sid,owner:sid=='sid' and owner=='input-owner'),'native_admitted')
        self.assertIsNone(self.store.claim(eid))
        self.assertEqual(self.store.reconcile_event(eid,lambda *args:False),'native_admitted')

    def test_query_error_is_durable_unknown_not_processed_or_reopened(self):
        self.assertTrue(hasattr(self.store,'native_prepared'),'native admission fence missing')
        eid=self.accepted();self.store.claim(eid,owner_pid=99999999)
        self.store.native_prepared(eid,'sid','input-owner')
        def unreadable(*args):raise OSError('native read failed')
        self.assertEqual(self.store.reconcile_event(eid,unreadable),'unknown')
        restarted=self.ui.UiStore(self.path,clock=lambda:101)
        self.assertEqual(restarted.event_status(eid),'unknown')
        self.assertEqual(restarted.accept(self.card,1,'a',self.actor)['status'],'duplicate')
        self.assertIsNone(restarted.claim(eid))

    def test_no_native_write_receipt_prevents_business_execution(self):
        self.assertTrue(hasattr(self.ui,'native_admission_gate'),'native fail-closed gate missing')
        eid=self.accepted();self.store.claim(eid)
        calls=[]
        def append(sid,row):calls.append(row)
        with self.assertRaises(self.ui.NativeAcceptanceUnknown):
            self.ui.native_admission_gate(self.store,eid,'sid','owner',{'role':'user','content':'接着查'},append,lambda *args:False)
        self.assertEqual(len(calls),1)
        self.assertEqual(self.store.event_status(eid),'unknown')

    def test_native_readback_receipt_survives_lost_journal_receipt(self):
        self.assertTrue(hasattr(self.ui,'native_admission_gate'),'native fail-closed gate missing')
        eid=self.accepted();self.store.claim(eid,owner_pid=99999999)
        rows={}
        self.ui.native_admission_gate(self.store,eid,'sid','owner',{'content':'接着查'},lambda sid,row:rows.update({sid:row}),lambda sid,owner:sid in rows)
        self.assertEqual(self.store.event_status(eid),'native_admitted')
        self.assertIsNone(self.store.claim(eid))

    def test_unknown_queries_native_receipt_even_while_original_process_lives(self):
        eid=self.accepted();self.store.claim(eid)
        self.store.native_prepared(eid,'sid','owner');self.store.settle(eid,'unknown')
        observed=[]
        def receipt(*args):observed.append(args);return True
        self.assertEqual(self.store.reconcile_event(eid,receipt),'native_admitted')
        self.assertEqual(len(observed),1)

class SendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ui=importlib.import_module('feishu_ui_delivery')
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=self.ui.UiStore(Path(self.tmp.name).resolve()/'ui.json')
        self.turn=self.ui.TrustedTurn('app','default','chat','user','s','t','root')

    async def test_unknown_readback_never_resends_or_falls_back(self):
        self.assertTrue(hasattr(self.ui,'deliver_once'),'single-slot transport missing')
        sends=[];reads=[]
        async def send(kind,payload,uuid,quote):sends.append((kind,uuid,quote));raise TimeoutError('uncertain')
        async def read(slot):reads.append(slot['uuid']);return None
        r=await self.ui.deliver_once(self.store,self.turn,'interactive','card',send,read,fallback='plain')
        self.assertEqual(r['status'],'unknown')
        r=await self.ui.deliver_once(self.store,self.turn,'interactive','card',send,read,fallback='plain')
        self.assertEqual(r['status'],'unknown')
        self.assertEqual(len(sends),1);self.assertGreaterEqual(len(reads),1)

    async def test_proven_failure_one_fallback_and_only_first_quotes(self):
        self.assertTrue(hasattr(self.ui,'deliver_once'),'single-slot transport missing')
        sent=[]
        async def send(kind,payload,uuid,quote):
            sent.append((kind,payload,uuid,quote))
            return dict(status='failed') if kind=='interactive' else dict(status='delivered',message_id='m')
        async def read(slot):return None
        r=await self.ui.deliver_once(self.store,self.turn,'interactive','card',send,read,fallback='facts')
        self.assertEqual(r['message_id'],'m');self.assertEqual(len(sent),2)
        self.assertTrue(sent[0][3]);self.assertTrue(sent[1][3]) # first was proven not accepted
        again=await self.ui.deliver_once(self.store,self.turn,'interactive','card',send,read,fallback='facts')
        self.assertEqual(again['message_id'],'m');self.assertEqual(len(sent),2)
        with self.assertRaises(ValueError):await self.ui.deliver_once(self.store,self.turn,'text','tail',send,read)

    async def test_progress_and_result_have_unique_slots_and_late_progress_does_not_create(self):
        self.assertTrue(hasattr(self.ui,'deliver_once'),'single-slot transport missing')
        sent=[]
        async def send(kind,payload,uuid,quote):sent.append((uuid,quote));return dict(status='delivered',message_id=str(len(sent)))
        async def read(slot):return None
        await self.ui.deliver_once(self.store,self.turn,'interactive','steps',send,read,slot='progress')
        await self.ui.deliver_once(self.store,self.turn,'interactive','result',send,read)
        await self.ui.deliver_once(self.store,self.turn,'interactive','steps',send,read,slot='progress')
        self.assertEqual(len(sent),2);self.assertEqual([s[1] for s in sent],[True,False])

@unittest.skipUnless(os.environ.get('HERMES_UI_AUDITED_SOURCE_ROOT'), 'actual audited native secret scope required')
class NativeCallbackScopeTests(unittest.TestCase):
    def test_callback_uses_native_guarded_scope_and_preserves_profile_isolation(self):
        runtime=Path(os.environ['HERMES_UI_AUDITED_SOURCE_ROOT'])
        interpreter=Path(os.environ['HERMES_UI_PYTHON'])
        with tempfile.TemporaryDirectory() as temp:
            home=Path(temp).resolve()
            env=dict(PATH=os.environ.get('PATH','/usr/bin:/bin'),
                     PYTHONPATH=str(Path(__file__).resolve().parent)+os.pathsep+str(runtime),
                     HERMES_HOME=str(home),PYTHONDONTWRITEBYTECODE='1')
            for boundary in ('callback','text','recover','recover_isolation'):
                with self.subTest(boundary=boundary):
                    env['UI_SCOPE_TEST_BOUNDARY']=boundary
                    boundary_home=home/boundary;boundary_home.mkdir()
                    env['HERMES_HOME']=str(boundary_home)
                    result=subprocess.run([str(interpreter),'-c',GUARDED_CALLBACK_SCOPE],env=env,
                                          capture_output=True,text=True,timeout=60)
                    self.assertEqual(result.returncode,0,result.stdout) # Never expose native exception messages/notes.
                    self.assertIn('NATIVE_CALLBACK_SCOPE_PASS',result.stdout)


GUARDED_CALLBACK_SCOPE=r'''
import asyncio,os,weakref
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from dataclasses import replace
import feishu_ui_delivery as ui
from gateway.run_turn import GatewayTurnMixin
from gateway.run import _profile_runtime_scope
from gateway.session_identity import RoutingIdentity
from hermes_constants import get_hermes_home
from agent import secret_scope as secrets
home=Path(os.environ['HERMES_HOME']); primary=home/'primary'; secondary=home/'secondary'
primary.mkdir();secondary.mkdir()
primary.joinpath('.env').write_text('HERMES_FEISHU_UI_MODE=test\nHERMES_FEISHU_UI_TEST_CHAT_IDS=chat\n')
secondary.joinpath('.env').write_text('HERMES_FEISHU_UI_MODE=legacy\nHERMES_FEISHU_UI_TEST_CHAT_IDS=other-chat\n')
class Adapter:pass
adapter=Adapter();adapter._app_id='app';adapter._owner_profile=None
identity=RoutingIdentity('default','default',primary,primary,multiplexed=True,transport=weakref.ref(adapter))
adapter._canonicalize=lambda source:identity
adapter._source_session_key=lambda source:'native-session-key'
adapter.build_source=lambda **kw:NS(platform=NS(value='feishu'),**kw)
source=adapter.build_source(chat_id='chat',chat_type='group',user_id='user',message_id='root',thread_id=None)
env={'HERMES_FEISHU_UI_MODE':'test','HERMES_FEISHU_UI_TEST_CHAT_IDS':'chat'}
b=ui.bind_turn(adapter,source,'sid','inbound','root',env=env)
cid=b.store.create_choice(b.turn,[{'id':'go','label':'接着查'}],message_id='card-message',route={'chat_type':'group','thread_id':None,'session_key':'native-session-key'})
class Runner(GatewayTurnMixin):
    config=NS(multiplex_profiles=True)
    session_store=NS(lookup_by_session_key=lambda key:NS(session_id='sid'))
    def _resolve_profile_home_for_source(self,source):return adapter._canonicalize(source).runtime_home
    def _profile_scope_for_source(self,source):
        scope_homes.append(self._resolve_profile_home_for_source(source))
        return super()._profile_scope_for_source(source)
scope_homes=[];adapter.gateway_runner=Runner()
async def sender(operator):return {'user_id':operator.user_id or operator.open_id,'user_name':'synthetic','user_id_alt':operator.union_id}
adapter._resolve_sender_profile=sender
adapter._is_interactive_operator_authorized=lambda uid:uid=='user'
adapter._loop=None
dispatch_contexts=[];scheduled=[]
async def check_task_scope():
    await asyncio.sleep(0)
    dispatch_contexts.append((get_hermes_home(),secrets.get_secret('HERMES_FEISHU_UI_MODE')))
def submit(loop,coro):
    if coro.cr_code.co_name=='dispatch_accepted':scheduled.append(asyncio.create_task(check_task_scope()))
    coro.close();return True
adapter._submit_on_loop=submit
value={'namespace':ui.NAMESPACE,'card_id':cid,'revision':1,'button_id':'go'}
data=NS(header=NS(app_id='app'),event=NS(action=NS(value=value),operator=NS(open_id='user',user_id='user',union_id='alt'),context=NS(open_chat_id='chat',open_message_id='card-message'),profile='secondary'))
async def main():
    secrets.set_multiplex_active(True)
    token=secrets.set_secret_scope(None)
    try:
        # The REAL fail-closed guard must reject even if process env contains a value.
        os.environ['HERMES_FEISHU_UI_MODE']='enabled'
        try:ui.ui_env()
        except secrets.UnscopedSecretError as exc:assert exc.secret_name=='HERMES_FEISHU_UI_MODE'
        else:raise AssertionError('unscoped guard did not fire')
        boundary=os.environ['UI_SCOPE_TEST_BOUNDARY']
        if boundary!='callback':
            hits=[];original_env=ui.ui_env
            def traced_env():
                try:return original_env()
                except secrets.UnscopedSecretError as exc:
                    hits.append(exc.secret_name);raise
            async def checked_dispatch(bound,event_id):
                assert get_hermes_home()==primary
                assert secrets.get_secret('HERMES_FEISHU_UI_MODE')=='test'
                dispatch_contexts.append('recovered')
            if boundary=='text':
                async def old_inbound(self,event):
                    assert get_hermes_home()==primary
                    assert secrets.get_secret('HERMES_FEISHU_UI_MODE')=='test'
                    return 'native-text'
                async def noop(*a,**k):pass
                Adapter._on_card_action_trigger=lambda self,data:'other-namespace'
                Adapter._dispatch_inbound_event=old_inbound
                Adapter.send=Adapter.edit_message=Adapter.send_native_task_card_progress=Adapter.stop_native_task_card_progress=noop
                Adapter.native_task_cards_enabled=lambda self:False
                ui.install_adapter(Adapter)
                incoming=NS(source=source,message_type=NS(value='text'),text='synthetic text',message_id='new-text')
                call=lambda:adapter._dispatch_inbound_event(incoming)
            else:
                good=b.store.accept(cid,1,'go',b.turn)['event_id']
                if boundary=='recover_isolation':
                    bad_turn=replace(b.turn,turn='stale-pending')
                    bad_cid=b.store.create_choice(bad_turn,[{'id':'go','label':'接着查'}],message_id='stale-message',route={'chat_type':'group','thread_id':None,'session_key':'native-session-key'})
                    bad=b.store.accept(bad_cid,1,'go',bad_turn)['event_id']
                    pending={e['event_id']:e for e in b.store.pending_events()}
                    b.store.pending_events=lambda:[pending[bad],pending[good]]
                    attempts=[];original_sender=adapter._resolve_sender_profile
                    async def first_binding_fails(operator):
                        attempts.append(1)
                        if len(attempts)==1:raise ValueError('PRIVATE_BINDING_FAILURE')
                        return await original_sender(operator)
                    adapter._resolve_sender_profile=first_binding_fails
                call=lambda:ui.recover_adapter(adapter)
            with patch.object(ui,'adapter_store',return_value=b.store),patch.object(ui,'ui_env',traced_env),patch.object(ui,'dispatch_accepted',checked_dispatch):
                try:result=await call()
                except secrets.UnscopedSecretError:result=None
            if hits:
                print('RED_REAL_GUARD boundary='+boundary+' key='+hits[0]+' call=bind_turn/ui_env/get_secret',flush=True)
                raise SystemExit(1)
            if boundary=='text':
                assert result=='native-text' and b.store.card(cid)['state']=='text_replied'
                assert adapter._on_card_action_trigger(NS(event=NS(action=NS(value={'namespace':'other'}))))=='other-namespace'
            else:
                assert dispatch_contexts==['recovered']
                if boundary=='recover_isolation':
                    assert len(attempts)==2
                    assert b.store.event_status(bad)=='accepted' and b.store.card(bad_cid)['state']=='selected'
                    assert b.store.event_status(good)=='accepted'
            assert secrets.current_secret_scope() is None
            print('NATIVE_CALLBACK_SCOPE_PASS: '+boundary+' real guard/native scope/context reset',flush=True)
            return
        with patch.object(ui,'adapter_store',return_value=b.store):
            try:first=await ui.accept_callback(adapter,data)
            except secrets.UnscopedSecretError as exc:
                print('RED_REAL_GUARD key='+exc.secret_name+' call=bind_turn/ui_env/get_secret',flush=True)
                raise SystemExit(1)
            assert first['status']=='accepted'
            assert secrets.current_secret_scope() is None
            again=await ui.accept_callback(adapter,data)
            assert again['status']=='duplicate' and len(b.store.pending_events())==1
            assert all(h==primary for h in scope_homes)
            await asyncio.gather(*scheduled)
            assert dispatch_contexts==[(primary,'test'),(primary,'test')]
            # An ambient secondary scope must neither choose the home nor leak after reset.
            with _profile_runtime_scope(secondary):
                assert (await ui.accept_callback(adapter,data))['status']=='duplicate'
                assert get_hermes_home()==secondary and secrets.get_secret('HERMES_FEISHU_UI_MODE')=='legacy'
            assert secrets.current_secret_scope() is None
            await asyncio.gather(*scheduled)
            assert dispatch_contexts[-1]==(primary,'test')
            before=len(scope_homes)
            adapter._owner_profile='secondary'
            assert (await ui.accept_callback(adapter,data))['status']=='rejected'
            assert len(scope_homes)==before
            adapter._owner_profile=None
            identity_old=identity
            globals()['identity']=replace(identity,runtime_profile='secondary',runtime_home=secondary)
            assert (await ui.accept_callback(adapter,data))['status']=='rejected'
            assert len(scope_homes)==before # Never open another profile's secrets for this UI namespace.
            globals()['identity']=identity_old
            data.event.operator.user_id='other-native-actor'
            assert (await ui.accept_callback(adapter,data))['status']=='rejected'
            assert len(b.store.pending_events())==1 and b.store.card(cid)['state']=='selected'
            assert secrets.current_secret_scope() is None
        print('NATIVE_CALLBACK_SCOPE_PASS: real guard; native runtime context; accept/duplicate; task scope; foreign profile/actor rejected; context restored',flush=True)
    finally:
        secrets.reset_secret_scope(token);secrets.set_multiplex_active(False)
try:asyncio.run(main())
except Exception as exc:
    import traceback
    frame=traceback.extract_tb(exc.__traceback__)[-1]
    print('SAFE_TEST_FAILURE type='+type(exc).__name__+' function='+frame.name+' line='+str(frame.lineno),flush=True)
    raise SystemExit(1)
'''


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from types import SimpleNamespace as NS
        self.NS=NS;self.ui=importlib.import_module('feishu_ui_delivery')
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.adapter=NS(_app_id='app')
        self.source=NS(platform=NS(value='feishu'),chat_id='chat',user_id='user',chat_type='group',thread_id='thread',message_id='root')
        self.identity=NS(runtime_profile='default',transport_profile='default',transport_inferred=False,runtime_home=Path(self.tmp.name).resolve(),adapter=lambda:self.adapter)
        self.adapter._canonicalize=lambda source:self.identity
        self.adapter._source_session_key=lambda source:'native-session-key'
        self.env={'HERMES_FEISHU_UI_MODE':'test','HERMES_FEISHU_UI_TEST_CHAT_IDS':'chat'}

    def bind(self):
        self.assertTrue(hasattr(self.ui,'bind_turn'),'host-bound presentation missing')
        return self.ui.bind_turn(self.adapter,self.source,'sid','inbound','root',env=self.env)

    async def test_live_turns_beyond_256_do_not_reject_or_evict_prior_state(self):
        from dataclasses import replace
        b=self.bind();first=self.ui._memory(b);first['plain_issues']=['keep']
        for i in range(257):
            other=replace(b,turn=replace(b.turn,turn='live-'+str(i)))
            try:self.ui._memory(other)
            except ValueError as exc:self.fail(f'live turn {i+1} rejected: {exc}')
        self.assertIs(self.ui._memory(b),first)
        self.assertEqual(first['plain_issues'],['keep'])

    async def test_empty_updates_and_cleanup_create_no_progress_before_plain_final(self):
        b=self.bind();sent=[]
        async def send(kind,payload,uuid,quote):
            sent.append((kind,payload,quote));return dict(status='delivered',message_id='m')
        async def read(slot):return None
        async def update(mid,card):self.fail('empty progress must not patch')
        with patch_runtime_transport(self.ui,send,read,update):
            await self.ui.progress_card(b,[])
            await self.ui.progress_card(b,[{'id':'hidden','title':'tool_describe','status':'complete'}])
            await self.ui.progress_card(b,[],finished=True)
            await self.ui.progress_card(b,[{'id':'late-cleanup','title':'web_search','status':'complete'}])
            self.assertEqual(sent,[])
            self.assertFalse(b.store.peek_delivery(b.turn,'progress'))
            await self.ui.final_card(b,'两个事实。')
            await self.ui.progress_card(b,[{'id':'late','title':'web_search','status':'complete'}])
        self.assertEqual(len(sent),1)
        self.assertEqual(sent[0],('text',json.dumps({'text':'两个事实。'},ensure_ascii=False),True))

    async def test_empty_soft_timeout_still_creates_once_and_cleanup_only_patches(self):
        b=self.bind();sent=[];patched=[]
        async def send(kind,payload,uuid,quote):
            sent.append(json.loads(payload));return dict(status='delivered',message_id='warning')
        async def read(slot):return None
        async def update(mid,card):patched.append((mid,card));return True
        with patch_runtime_transport(self.ui,send,read,update):
            await self.ui.progress_card(b,[],warning=True)
            await self.ui.progress_card(b,[],finished=True)
            await self.ui.progress_card(b,[{'id':'late','title':'web_search','status':'complete'}])
        self.assertEqual(len(sent),1);self.assertEqual(len(patched),1)
        self.assertEqual(sent[0]['config']['summary']['content'],'这件事比预想的慢，我还在做，好了告诉你。')
        self.assertEqual(patched[0][0],'warning')

    async def test_model_can_stage_semantics_only_under_real_host_binding(self):
        b=self.bind();payload={'conclusion':'合成结果','groups':[],'question':'接着查吗？','buttons':[{'id':'go','label':'接着查','kind':'primary'}]}
        self.assertEqual(json.loads(self.ui.present_result(payload))['status'],'unavailable')
        token=self.ui.CURRENT.set(b)
        try:
            self.assertEqual(json.loads(self.ui.present_result(payload))['status'],'staged')
            self.assertNotIn('deliveries',self.adapter.__dict__) # staging isn't a send
            self.assertEqual(json.loads(self.ui.present_result(dict(payload,chat_id='other')))['status'],'invalid')
        finally:self.ui.CURRENT.reset(token)

    async def test_target_provenance_and_profile_fail_closed(self):
        self.bind()
        self.assertIsNone(self.ui.bind_turn(self.adapter,self.source,'sid','t','root',env={}))
        self.identity.transport_inferred=True
        self.assertIsNone(self.ui.bind_turn(self.adapter,self.source,'sid','t','root',env=self.env))
        self.identity.transport_inferred=False;self.identity.runtime_profile='school'
        self.assertIsNone(self.ui.bind_turn(self.adapter,self.source,'sid','t','root',env={'HERMES_FEISHU_UI_MODE':'enabled'}))
        self.identity.runtime_profile='default';self.source.chat_type='dm'
        self.assertIsNone(self.ui.bind_turn(self.adapter,self.source,'sid','t','root',env=self.env))

    async def test_plain_validation_preserves_facts_and_restart_exact(self):
        self.bind()
        original='## 标题\n\n**甲**事实。**乙**事实。\n\n'+('长事实。'*8)
        normalized,issues=self.ui.validate_plain(original)
        self.assertEqual(normalized,original);self.assertTrue(issues)
        self.assertEqual(self.ui.restart_text(self.adapter,self.source,'old',env=self.env),'秘秘要重启一下，手上的事会中断。回来后发任意消息，我接着做。')
        self.assertEqual(self.ui.restart_text(self.adapter,self.source,'old',env={}),'old')

    async def test_request_guidance_and_registry_handler_are_presentation_only(self):
        self.bind();entries=[]
        class Registry:
            def register(inner,**entry):entries.append(entry)
        self.ui.register_tool(Registry())
        self.assertEqual(entries[0]['name'],'present_result')
        self.assertIn('最多 3 段',self.ui.REQUEST_GUIDANCE)
        self.assertNotIn('chat_id',entries[0]['schema']['parameters']['properties'])

    async def test_input_progress_result_create_two_then_only_patch(self):
        b=self.bind();self.assertTrue(hasattr(self.ui,'progress_card'),'native progress/final lane missing')
        created=[];patched=[]
        async def raw(kind,payload,uuid,quote):created.append((kind,payload,uuid,quote));return dict(status='delivered',message_id='m'+str(len(created)))
        async def read(slot):return None
        async def patch_card(mid,card):patched.append((mid,card));return True
        with patch_runtime_transport(self.ui,raw,read,patch_card):
            await self.ui.progress_card(b,[{'id':'a','tool_name':'web_search','status':'in_progress'}])
            await self.ui.progress_card(b,[{'id':'a','tool_name':'web_search','status':'complete'}])
            token=self.ui.CURRENT.set(b)
            try:self.ui.present_result({'conclusion':'合成完成','groups':[],'question':'接着查吗？','buttons':[{'id':'go','label':'接着查','kind':'primary'}]})
            finally:self.ui.CURRENT.reset(token)
            r=await self.ui.final_card(b,'tail')
            await self.ui.progress_card(b,[{'id':'late','tool_name':'web_search','status':'in_progress'}])
            await self.ui.final_card(b,'different tail')
        self.assertEqual(len(created),2);self.assertTrue(created[0][3]);self.assertFalse(created[1][3])
        self.assertEqual(r['status'],'delivered');self.assertEqual(len(patched),2)
        self.assertNotIn('tail',created[-1][1])

    async def test_no_tool_one_plain_result_and_fact_preserving_validation(self):
        b=self.bind();self.assertTrue(hasattr(self.ui,'final_card'),'native final lane missing')
        sent=[]
        async def raw(kind,payload,uuid,quote):sent.append((kind,payload,quote));return dict(status='delivered',message_id='m')
        async def read(slot):return None
        async def patch_card(mid,card):raise AssertionError('no progress expected')
        with patch_runtime_transport(self.ui,raw,read,patch_card):await self.ui.final_card(b,'两个事实。')
        self.assertEqual(sent,[('text',json.dumps({'text':'两个事实。'},ensure_ascii=False),True)])

    async def test_callback_trusts_native_actor_and_server_label_not_command(self):
        b,cid,data=self.callback_fixture()
        with patch.object(self.ui,'ui_env',lambda:self.env),patch.object(self.ui,'adapter_store',return_value=b.store):
            result=await self.ui.accept_callback(self.adapter,data)
            again=await self.ui.accept_callback(self.adapter,data)
        self.assertEqual(result['status'],'accepted');self.assertEqual(again['status'],'duplicate')
        self.assertEqual(b.store.pending_events()[0]['label'],'接着查')
        data.event.operator.open_id='other'
        with patch.object(self.ui,'ui_env',lambda:self.env),patch.object(self.ui,'adapter_store',return_value=b.store):self.assertEqual((await self.ui.accept_callback(self.adapter,data))['status'],'rejected')

    async def test_callback_diagnostics_keep_acceptance_and_never_log_payload_or_ids(self):
        b,cid,data=self.callback_fixture()
        data.event.operator.user_id='PRIVATE_TENANT_ID'
        data.event.operator.union_id='PRIVATE_UNION_ID'
        data.event.action.value['private_payload']='PRIVATE_PAYLOAD'
        # Extra model fields still fail callback validation; don't change that contract.
        del data.event.action.value['private_payload']
        data.event.private_payload='PRIVATE_PAYLOAD'
        with patch.object(self.ui,'ui_env',lambda:self.env),patch.object(self.ui,'adapter_store',return_value=b.store):
            with self.assertLogs('gateway.feishu_ui',level='INFO') as logs:
                accepted=await self.ui.accept_callback(self.adapter,data)
                duplicate=await self.ui.accept_callback(self.adapter,data)
                data.event.operator.open_id='PRIVATE_OTHER_ACTOR'
                rejected=await self.ui.accept_callback(self.adapter,data)
        self.assertEqual([x['status'] for x in (accepted,duplicate,rejected)],['accepted','duplicate','rejected'])
        self.assertEqual(len(b.store.pending_events()),1)
        events=[json.loads(record.getMessage().removeprefix('callback ')) for record in logs.records]
        self.assertIn({'stage':'decision','status':'accepted'},events)
        self.assertIn({'stage':'decision','status':'duplicate'},events)
        self.assertIn({'stage':'reject_operator_authorization','status':'rejected'},events)
        wire='\n'.join(logs.output)
        for secret in (cid,'PRIVATE_TENANT_ID','PRIVATE_UNION_ID','PRIVATE_PAYLOAD','PRIVATE_OTHER_ACTOR','card-message','native-session-key','接着查'):
            self.assertNotIn(secret,wire)
        for event in events:
            self.assertLessEqual(set(event),{'stage','status','error_type','same_loop','open_id_present','user_id_present','union_id_present'})

    async def test_callback_wrapper_diagnostics_preserve_same_loop_unknown_and_other_namespaces(self):
        import asyncio
        from unittest.mock import AsyncMock
        NS=self.NS
        class Adapter:
            def _on_card_action_trigger(self,data):return 'legacy-response'
            def _card_response(self,card=None):return NS(card=card)
            def _loop_accepts_callbacks(self,loop):return True
            async def _dispatch_inbound_event(self,event):pass
            async def send(self,*a,**k):pass
            async def edit_message(self,*a,**k):pass
            def native_task_cards_enabled(self):return False
            async def send_native_task_card_progress(self,*a,**k):pass
            async def stop_native_task_card_progress(self,*a,**k):pass
        self.ui.install_adapter(Adapter)
        adapter=Adapter();adapter._loop=asyncio.get_running_loop()
        data=NS(event=NS(action=NS(value={'namespace':self.ui.NAMESPACE,'secret':'PRIVATE_PAYLOAD'}),operator=NS(open_id='PRIVATE_OPEN_ID',user_id=None,union_id='PRIVATE_UNION_ID')))
        toast_module='lark_oapi.event.callback.model.p2_card_action_trigger'
        with patch.dict('sys.modules',{toast_module:NS(CallBackToast=NS)}),patch.object(self.ui,'accept_callback',new_callable=AsyncMock) as accept:
            with self.assertLogs('gateway.feishu_ui',level='INFO') as logs:
                response=adapter._on_card_action_trigger(data)
            self.assertEqual(response.toast.content,'正在核对，请稍候')
            accept.assert_not_called() # Diagnose the existing branch; no speculative behavior fix.
            events=[json.loads(r.getMessage().removeprefix('callback ')) for r in logs.records]
            self.assertIn({'stage':'arrival','open_id_present':True,'user_id_present':False,'union_id_present':True},events)
            self.assertIn({'stage':'loop','same_loop':True},events)
            self.assertIn({'stage':'response','status':'unknown'},events)
            data.event.action.value={'namespace':'other'}
            import logging
            with patch.object(logging.getLogger('gateway.feishu_ui'),'info') as logger:
                self.assertEqual(adapter._on_card_action_trigger(data),'legacy-response')
                logger.assert_not_called()
            data.event.action.value={'namespace':self.ui.NAMESPACE}
            adapter._loop=object()
            def fail_dispatch(coro,loop):
                coro.close();raise ValueError('PRIVATE_EXCEPTION_MESSAGE')
            with patch('asyncio.run_coroutine_threadsafe',side_effect=fail_dispatch):
                with self.assertLogs('gateway.feishu_ui',level='INFO') as failed:
                    response=adapter._on_card_action_trigger(data)
            self.assertEqual(response.toast.content,'正在核对，请稍候')
            self.assertIn({'stage':'dispatch_exception','error_type':'ValueError'},[json.loads(r.getMessage().removeprefix('callback ')) for r in failed.records])
            self.assertNotIn('PRIVATE_EXCEPTION_MESSAGE','\n'.join(failed.output))
        for secret in ('PRIVATE_PAYLOAD','PRIVATE_OPEN_ID','PRIVATE_UNION_ID'):
            self.assertNotIn(secret,'\n'.join(logs.output))

    def callback_fixture(self):
        b=self.bind();self.assertTrue(hasattr(self.ui,'accept_callback'),'native callback glue missing')
        cid=b.store.create_choice(b.turn,[{'id':'go','label':'接着查'}],message_id='card-message',route={'thread_id':'thread','chat_type':'group','session_key':'native-session-key'})
        self.adapter.build_source=lambda **kw:self.NS(platform=self.NS(value='feishu'),**kw)
        async def sender(identity):return {'user_id':identity.open_id,'user_name':'u','user_id_alt':''}
        self.adapter._resolve_sender_profile=sender
        self.adapter._is_interactive_operator_authorized=lambda uid:uid=='user'
        self.adapter.gateway_runner=self.NS(session_store=self.NS(lookup_by_session_key=lambda key:self.NS(session_id='sid')))
        self.adapter._submit_on_loop=lambda loop,coro:(coro.close() or True)
        self.adapter._loop=None
        value={'namespace':self.ui.NAMESPACE,'card_id':cid,'revision':1,'button_id':'go'}
        data=self.NS(header=self.NS(app_id='app'),event=self.NS(action=self.NS(value=value),operator=self.NS(open_id='user'),context=self.NS(open_chat_id='chat',open_message_id='card-message')))
        return b,cid,data

    async def test_ui_render_failure_after_durable_acceptance_does_not_lose_dispatch(self):
        b,cid,data=self.callback_fixture();scheduled=[]
        def submit(loop,coro):scheduled.append(coro.cr_code.co_name);coro.close();return True
        self.adapter._submit_on_loop=submit
        with patch.object(self.ui,'ui_env',lambda:self.env),patch.object(self.ui,'adapter_store',return_value=b.store),patch.object(self.ui,'selected_card',side_effect=ValueError('UI rendering failed')):
            result=await self.ui.accept_callback(self.adapter,data)
        self.assertEqual(result['status'],'accepted');self.assertIn('dispatch_accepted',scheduled)
        self.assertEqual(b.store.event_status(result['event_id']),'accepted')

    async def test_over_budget_plain_fallback_preserves_all_attention_facts(self):
        b=self.bind();token=self.ui.CURRENT.set(b)
        rows=[{'id':'r'+str(i),'title':'合成关注'+str(i),'subtitle':'合成细节'+str(i),'status_class':'todo','status_text':'待查','tile':'T','source_url':'https://example.org/synthetic/'+str(i)} for i in range(31)]
        try:self.ui.present_result({'conclusion':'合成待查','groups':[{'id':'g','rows':rows}]})
        finally:self.ui.CURRENT.reset(token)
        sent=[]
        async def raw(kind,payload,uuid,quote):sent.append(payload);return dict(status='delivered',message_id='plain')
        async def read(slot):return None
        async def update(mid,card):return True
        with patch_runtime_transport(self.ui,raw,read,update):await self.ui.final_card(b,'模型尾随，不含明细。')
        for row in rows:
            self.assertIn(row['title'],sent[0]);self.assertIn(row['subtitle'],sent[0]);self.assertIn(row['source_url'],sent[0])

    async def test_restart_remote_card_choice_update_matches_live_renderer_states(self):
        b,cid,data=self.callback_fixture()
        from feishu_result_cards import validate_result,render_result
        view=validate_result({'conclusion':'合成选择','groups':[],'buttons':[{'id':'go','label':'接着查','kind':'primary'}]})
        wire=render_result(view,capabilities={'card_id':cid,'revision':1})
        b.store.accept(cid,1,'go',b.turn);c=b.store.card(cid)
        self.ui.disable_choice_wire(wire,c,cid)
        raw=json.dumps(wire,ensure_ascii=False)
        self.assertIn('done_outlined',raw);self.assertIn('已选择 · ',raw)

    async def test_wire_disabled_buttons_match_renderer_neutral_background(self):
        from feishu_result_cards import validate_result,render_result
        b,cid,data=self.callback_fixture()
        view=validate_result({'conclusion':'合成选择','groups':[],'buttons':[
            {'id':'go','label':'接着查','kind':'primary'},
            {'id':'stop','label':'先这样','kind':'secondary'}]})
        def buttons(node):
            if isinstance(node,dict):
                if any(v.get('type')=='callback' for v in node.get('behaviors',[])):yield node
                for value in node.values():yield from buttons(value)
            elif isinstance(node,list):
                for value in node:yield from buttons(value)
        for chosen in (None,'go','stop'):
            card={'state':'selected','chosen_button_id':chosen,'selected_at':'18:42'} if chosen else {'state':'text_replied'}
            with self.subTest(chosen=chosen):
                wire=render_result(view,capabilities={'card_id':cid,'revision':1})
                self.ui.disable_choice_wire(wire,card,cid)
                for node in buttons(wire):
                    bid=node['behaviors'][0]['value']['button_id'];label=node['elements'][0]
                    self.assertTrue(node['disabled'])
                    if bid==chosen:
                        self.assertEqual(node['background_style'],'cus-btn' if bid=='go' else 'cus-group')
                        self.assertEqual(label['text']['text_color'],'cus-btn-text' if bid=='go' else 'default')
                        self.assertEqual(label['icon']['token'],'done_outlined')
                    else:
                        self.assertEqual(node['background_style'],'cus-group')
                        self.assertEqual(label['text']['text_color'],'cus-text-3')
                        self.assertNotIn('icon',label)
                self.assertEqual(wire,render_result(view,card,{'card_id':cid,'revision':1}))

    async def test_restart_choice_restores_original_wire_despite_lossy_get_message(self):
        from dataclasses import replace
        from types import ModuleType
        from feishu_result_cards import validate_result,render_result
        args={'conclusion':'合成原始事实','groups':[{'id':'g','title':'合成明细','rows':[{'id':'r','title':'合成条目','subtitle':'保留全部细节','status_class':'todo','status_text':'待查','source_url':'https://example.org/synthetic'}]}],
              'question':'继续吗？','buttons':[{'id':'go','label':'接着查','kind':'primary'}]}
        lossy={'elements':[{'tag':'text','text':'合成回读投影'}],'title':'合成标题'}
        sdk=ModuleType('lark_oapi.api.im.v1')
        builder=self.NS();builder.message_id=lambda mid:builder;builder.build=lambda:object()
        sdk.GetMessageRequest=self.NS(builder=lambda:builder)
        for state in ('selected','text_replied'):
            with self.subTest(state=state):
                b=self.bind();b=replace(b,turn=replace(b.turn,turn='restore-'+state))
                token=self.ui.CURRENT.set(b)
                try:self.ui.present_result(args)
                finally:self.ui.CURRENT.reset(token)
                sent=[];patched=[];reads=[]
                async def raw(kind,payload,uuid,quote):
                    snapshot=b.store._choice_wire_path(self.ui.digest([self.ui.NAMESPACE,self.ui.asdict(b.turn)])[:32])
                    self.assertEqual(json.loads(snapshot.read_text())['payload'],payload)
                    sent.append((kind,payload));return dict(status='delivered',message_id='restore-message')
                async def read(slot):return None
                async def update(mid,wire):patched.append((mid,wire));return True
                async def blocking(method,request):
                    reads.append(1);return self.NS(success=lambda:True,data=self.NS(items=[self.NS(body=self.NS(content=json.dumps(lossy)))]))
                self.adapter._client=self.NS(im=self.NS(v1=self.NS(message=self.NS(get=lambda request:None))))
                self.adapter._run_blocking=blocking;self.adapter._response_succeeded=lambda r:r.success()
                with patch_runtime_transport(self.ui,raw,read,update),patch.dict('sys.modules',{'lark_oapi.api.im.v1':sdk}):
                    await self.ui.final_card(b,'unused model tail')
                    cid=self.ui.digest([self.ui.NAMESPACE,self.ui.asdict(b.turn)])[:32]
                    self.adapter.__dict__.pop('_assisthub_ui_turns',None)
                    b=replace(b,store=self.ui.UiStore(b.store.path))
                    if state=='selected':
                        eid=b.store.accept(cid,1,'go',b.turn)['event_id']
                        b.store.claim(eid);b.store.settle(eid,'processed')
                    else:self.assertEqual(b.store.text_replied(b.turn),[cid])
                    await self.ui.update_choice(b,cid)
                    expected=render_result(validate_result(args),choice=b.store.card(cid),capabilities={'card_id':cid,'revision':1})
                    self.assertEqual(patched,[('restore-message',expected)])
                    self.assertEqual(reads,[]) # The SDK projection is deliberately never a restoration source.
                    self.assertEqual(len(sent),1)
                    if state=='selected':
                        self.assertEqual(b.store.accept(cid,1,'go',b.turn)['status'],'duplicate')
                        self.assertIsNone(b.store.claim(eid))

    async def test_legacy_lossy_restore_and_failed_patch_never_send_or_reopen(self):
        b,cid,data=self.callback_fixture();eid=b.store.accept(cid,1,'go',b.turn)['event_id']
        b.store.claim(eid);b.store.settle(eid,'unknown')
        async def no_send(*args):self.fail('choice synchronization must never create a message')
        async def read(slot):return None
        async def no_patch(*args):self.fail('legacy card has no verified original wire')
        with patch_runtime_transport(self.ui,no_send,read,no_patch):
            self.assertIsNone(await self.ui.update_choice(b,cid))
        self.assertEqual(b.store.event_status(eid),'unknown');self.assertIsNone(b.store.claim(eid))
        from feishu_result_cards import validate_result,render_result
        view=validate_result({'conclusion':'合成完整事实','groups':[],'buttons':[{'id':'go','label':'接着查','kind':'primary'}]})
        payload=json.dumps(render_result(view,capabilities={'card_id':cid,'revision':1}),ensure_ascii=False)
        b.store.save_choice_wire(cid,b.turn,payload);fingerprint=self.ui.digest(['interactive',payload])
        b.store.begin_delivery(b.turn,fingerprint);b.store.delivery_state(b.turn,fingerprint,'delivered',message_id='card-message')
        async def failed_patch(*args):return False
        with patch_runtime_transport(self.ui,no_send,read,failed_patch):
            self.assertIsNone(await self.ui.update_choice(b,cid))
        self.assertEqual(b.store.event_status(eid),'unknown');self.assertIsNone(b.store.claim(eid))

    async def test_choice_snapshot_write_failure_preserves_facts_and_unknown_never_retries(self):
        from dataclasses import replace
        b=self.bind();args={'conclusion':'合成原件','groups':[{'id':'g','rows':[{'id':'r','title':'合成事实','subtitle':'合成细节','status_class':'todo','status_text':'待查','source_url':'https://example.org/synthetic'}]}],'buttons':[{'id':'go','label':'接着查','kind':'primary'}]}
        token=self.ui.CURRENT.set(b)
        try:self.ui.present_result(args)
        finally:self.ui.CURRENT.reset(token)
        sent=[]
        async def raw(kind,payload,uuid,quote):
            sent.append((kind,payload));return dict(status='delivered',message_id='plain') if kind=='text' else dict(status='unknown')
        async def read(slot):return None
        async def update(*args):self.fail('inactive unknown card must not patch')
        writer=b.store.writer
        def fail_snapshot(path,value):
            if path.parent.name.endswith('.cards'):raise OSError('synthetic snapshot failure')
            return writer(path,value)
        with patch_runtime_transport(self.ui,raw,read,update):
            b.store.writer=fail_snapshot
            self.assertEqual((await self.ui.final_card(b,'tail'))['status'],'delivered')
            self.assertEqual(sent[0][0],'text')
            for fact in ('合成原件','合成事实','合成细节','待查','https://example.org/synthetic'):self.assertIn(fact,sent[0][1])
            b.store.writer=writer
            self.adapter.__dict__.pop('_assisthub_ui_turns',None)
            token=self.ui.CURRENT.set(b)
            try:self.ui.present_result(args)
            finally:self.ui.CURRENT.reset(token)
            b.store.writer=fail_snapshot
            await self.ui.final_card(b,'tail')
            self.assertEqual(len(sent),1) # Delivered plain fallback is never sent twice.
            b.store.writer=writer;b=replace(b,turn=replace(b.turn,turn='unknown-send'))
            token=self.ui.CURRENT.set(b)
            try:self.ui.present_result(args)
            finally:self.ui.CURRENT.reset(token)
            await self.ui.final_card(b,'tail')
            self.assertEqual(b.store.peek_delivery(b.turn)['status'],'unknown')
            self.adapter.__dict__.pop('_assisthub_ui_turns',None)
            token=self.ui.CURRENT.set(b)
            try:self.ui.present_result(args)
            finally:self.ui.CURRENT.reset(token)
            b.store.writer=fail_snapshot
            await self.ui.final_card(b,'tail')
            self.assertEqual(b.store.peek_delivery(b.turn)['status'],'unknown')
        self.assertEqual(len(sent),2);self.assertEqual(sent[1][0],'interactive')

    async def test_native_http_rejection_is_proven_failure_not_business_code_guess(self):
        b=self.bind();response=self.NS(success=lambda:False,code=230001,raw=self.NS(status_code=400))
        async def blocking(method,request):return response
        self.adapter._client=self.NS(im=self.NS(v1=self.NS(message=self.NS(reply=lambda req:None))))
        self.adapter._run_blocking=blocking
        self.adapter._build_reply_message_body=lambda **kw:kw
        self.adapter._build_reply_message_request=lambda root,body:(root,body)
        self.adapter._response_succeeded=lambda r:r.success()
        self.assertEqual((await self.ui.native_send(b,'interactive','card','uuid',True))['status'],'failed')
        response.raw.status_code=503
        self.assertEqual((await self.ui.native_send(b,'interactive','card','uuid',True))['status'],'unknown')
        response.raw.status_code=408
        self.assertEqual((await self.ui.native_send(b,'interactive','card','uuid',True))['status'],'unknown')

    async def test_native_prepare_gate_uses_actual_transcript_receipt(self):
        b=self.bind();self.assertTrue(hasattr(self.ui,'native_gate_for_turn'),'native turn fence missing')
        cid=b.store.create_choice(b.turn,[{'id':'go','label':'接着查'}],message_id='m')
        eid=b.store.accept(cid,1,'go',b.turn)['event_id'];b.store.claim(eid)
        calls=[]
        native=self.NS(append_to_transcript=lambda sid,row:calls.append((sid,row)),has_input_owner=lambda sid,owner:True)
        runner=self.NS(session_store=native,_hmwa_user_transcript_entry=lambda event,prepared,ts:{'role':'user','content':'接着查','message_id':eid,'display_metadata':{'gateway_input_owner':'owner'}})
        event=self.NS(message_id=eid,_assisthub_ui=b,_gateway_active_turn_session_key=b.session_key,_gateway_active_turn_token='durable-native-token')
        self.ui.native_gate_for_turn(runner,event,self.NS(persistence_session_id='sid',persistence_owner='owner'))
        self.assertEqual(b.store.event_status(eid),'native_admitted');self.assertEqual(calls[0][1]['message_id'],eid)

    async def test_native_gate_rejects_missing_durable_resume_marker(self):
        b=self.bind();cid=b.store.create_choice(b.turn,[{'id':'go','label':'接着查'}],message_id='m')
        eid=b.store.accept(cid,1,'go',b.turn)['event_id'];b.store.claim(eid)
        calls=[]
        runner=self.NS(session_store=self.NS(append_to_transcript=lambda *a:calls.append(a),has_input_owner=lambda *a:True),_hmwa_user_transcript_entry=lambda *a:{})
        with self.assertRaises(self.ui.NativeAcceptanceUnknown):self.ui.native_gate_for_turn(runner,self.NS(message_id=eid,_assisthub_ui=b),self.NS(persistence_session_id='sid',persistence_owner='owner'))
        self.assertEqual(calls,[]);self.assertEqual(b.store.event_status(eid),'unknown')

    async def test_plain_fallback_never_activates_undelivered_choice(self):
        b=self.bind();token=self.ui.CURRENT.set(b)
        try:self.ui.present_result({'conclusion':'合成选择','groups':[],'question':'接着查吗？','buttons':[{'id':'go','label':'接着查','kind':'primary'}]})
        finally:self.ui.CURRENT.reset(token)
        async def raw(kind,payload,uuid,quote):return dict(status='failed') if kind=='interactive' else dict(status='delivered',message_id='plain')
        async def read(slot):return None
        async def update(mid,card):return True
        with patch_runtime_transport(self.ui,raw,read,update):await self.ui.final_card(b,'事实。')
        cid=self.ui.digest([self.ui.NAMESPACE,self.ui.asdict(b.turn)])[:32]
        self.assertFalse(b.store.card(cid)['active'])

    async def test_adapter_wrapper_preserves_legacy_approval_other_namespace_and_rejects_ui_interims(self):
        b=self.bind();self.assertTrue(hasattr(self.ui,'install_adapter'),'adapter wrapper missing')
        class Adapter:
            def _on_card_action_trigger(inner,data):return 'native-approval-or-command'
            async def _dispatch_inbound_event(inner,event):return 'native-text'
            async def send(inner,*args,**kwargs):return 'legacy-send'
            async def edit_message(inner,*args,**kwargs):return 'legacy-edit'
            def native_task_cards_enabled(inner):return False
            async def send_native_task_card_progress(inner,*args,**kwargs):return 'legacy-progress'
            async def stop_native_task_card_progress(inner,*args,**kwargs):return 'legacy-stop'
        self.ui.install_adapter(Adapter)
        adapter=Adapter();b=__import__('dataclasses').replace(b,adapter=adapter)
        self.assertEqual(await adapter.send('chat','old'),'legacy-send')
        data=self.NS(event=self.NS(action=self.NS(value={'hermes_action':'approve'})))
        self.assertEqual(adapter._on_card_action_trigger(data),'native-approval-or-command')
        data.event.action.value={'namespace':'other'}
        self.assertEqual(adapter._on_card_action_trigger(data),'native-approval-or-command')
        token=self.ui.CURRENT.set(b)
        try:
            with patch.object(self.ui,'send_result',lambda d:self.NS(success=d.get('status')=='delivered',retryable=False,error=d.get('status'))):
                result=await adapter.send('chat','Thinking...')
                self.assertFalse(result.success)
        finally:self.ui.CURRENT.reset(token)

    async def test_final_wrapper_consumes_only_ui_turn_and_preserves_legacy_exact(self):
        b=self.bind();self.assertTrue(hasattr(self.ui,'install_base'),'native final wrapper missing')
        class Base:
            async def send_final_ledgered(inner,event,session_key,text_content,metadata,*,reply_to,is_ephemeral_response=False):return 'legacy',self.adapter
            def _final_delivery_adapter(inner,source):return self.adapter
        self.ui.install_base(Base);base=Base()
        event=self.NS(source=self.source,message_id='inbound')
        self.assertEqual((await base.send_final_ledgered(event,'key','old',{},reply_to='root'))[0],'legacy')
        event._assisthub_ui=b
        with patch.object(self.ui,'final_card',return_value={'status':'delivered','message_id':'m'}),patch.object(self.ui,'send_result',lambda d:self.NS(success=d['status']=='delivered',message_id=d['message_id'])):
            result,adapter=await base.send_final_ledgered(event,'key','tail',{},reply_to='root')
        self.assertTrue(result.success);self.assertIs(adapter,self.adapter)

    async def test_display_quiets_surfaces_and_soft_warning_updates_same_progress(self):
        b=self.bind();self.assertTrue(hasattr(self.ui,'install_turn'),'native request/display wrapper missing')
        class Turns:
            async def _hmwa_prepare_turn(inner,event,source,session_entry,session_key,quick,generation):return None,[]
            async def _run_agent(inner,message,context_prompt,history,source,session_id,**kw):return context_prompt
            def _run_agent_display_settings(inner,source):return self.NS(enabled_toolsets=['old'],disabled_toolsets=[],tool_progress_enabled=True,interim_assistant_messages_enabled=True,_thinking_enabled=True,_native_slack_task_cards=False,needs_progress_queue=True,resolve_display_setting=lambda *a,**k:True,_display_surface_mode=lambda *a,**k:'raw')
            def _proxy_stream_consumer(inner,*a,**kw):return 'old-stream'
            async def _run_agent_inactivity_warning(inner,*a,**kw):raise AssertionError('new UI cannot emit a warning bubble')
            async def _run_agent_notify_long_running(inner,*a,**kw):raise AssertionError('new UI cannot emit heartbeat bubbles')
            def _hmwa_prepend_reasoning(inner,result,response,source,silence):return 'old-reasoning'
            def _hmwa_runtime_footer_line(inner,result,source,seconds):return 'old-footer'
        self.ui.install_turn(Turns);turns=Turns();token=self.ui.CURRENT.set(b)
        try:
            with patch.object(self.ui,'ensure_tool_registered'):disp=turns._run_agent_display_settings(self.source)
            self.assertFalse(disp.interim_assistant_messages_enabled);self.assertFalse(disp._thinking_enabled)
            self.assertFalse(disp.resolve_display_setting({},'feishu','streaming',True))
            self.assertIn('assisthub-ui',disp.enabled_toolsets)
            with patch.object(self.ui,'progress_card',return_value={'status':'delivered'}) as progress:
                await turns._run_agent_inactivity_warning(None,self.source,{})
                self.assertTrue(progress.call_args.kwargs['warning'])
            self.assertIsNone(turns._proxy_stream_consumer(self.source,None,None,None))
        finally:self.ui.CURRENT.reset(token)


from contextlib import contextmanager
from unittest.mock import patch
@contextmanager
def patch_runtime_transport(ui,raw,read,patch_card):
    async def transport(b,kind,payload,uuid,quote):return await raw(kind,payload,uuid,quote)
    async def readback(b,slot):return await read(slot)
    async def update(b,mid,card):return await patch_card(mid,card)
    with patch.object(ui,'native_send',transport),patch.object(ui,'native_readback',readback),patch.object(ui,'native_patch',update):yield

if __name__=='__main__':unittest.main()


class EvidenceExpiryTests(unittest.TestCase):
    setUp=DeliveryTests.setUp

    def test_expired_available_rejects_without_event_or_text_close(self):
        self.store.clock=lambda:86501
        self.assertEqual(self.store.accept(self.card,1,'a',self.actor),{'status':'rejected','reason':'expired'})
        self.assertEqual(self.store.card(self.card)['state'],'available')
        with self.store.transaction() as state:self.assertEqual(state['events'],{})
        self.assertEqual(self.store.text_replied(self.actor),[])
        self.assertEqual(self.store.card(self.card)['state'],'available')

    def test_expired_selected_is_duplicate_but_unauthorized_does_not_leak_reason(self):
        selected=self.store.accept(self.card,1,'a',self.actor)
        self.store.clock=lambda:86501
        self.assertEqual(self.store.accept(self.card,1,'b',self.actor),
            {'status':'duplicate','event_id':selected['event_id']})
        from dataclasses import replace
        self.assertEqual(self.store.accept(self.card,1,'a',replace(self.actor,user='other')),{'status':'rejected'})
        self.assertEqual(self.store.accept(self.card,2,'a',self.actor),{'status':'rejected'})
        self.assertEqual(self.store.accept(self.card,1,'unknown',self.actor),{'status':'rejected'})

    def test_restart_uses_persisted_absolute_expiry(self):
        restarted=self.ui.UiStore(self.path,clock=lambda:86501)
        self.assertEqual(restarted.accept(self.card,1,'a',self.actor),{'status':'rejected','reason':'expired'})
        with restarted.transaction() as state:self.assertEqual(state['version'],1)


class EvidenceRuntimeTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=RuntimeTests.asyncSetUp
    bind=RuntimeTests.bind

    async def test_both_ui_tools_registered_with_default_profile_gate(self):
        import dataclasses
        entries=[]
        class Registry:
            def register(inner,**entry):entries.append(entry)
        self.ui.register_tool(Registry())
        self.assertEqual([e['name'] for e in entries],['present_result','present_evidence'])
        entry=entries[1]
        self.assertIs(entry['handler'],self.ui.present_evidence)
        self.assertFalse(entry['check_fn']())
        b=self.bind()
        with self.context(b,None):self.assertTrue(entry['check_fn']())
        b=dataclasses.replace(b,turn=dataclasses.replace(b.turn,profile='school'))
        with self.context(b,None):self.assertFalse(entry['check_fn']())

    async def test_registration_repairs_partial_registry_without_duplicates(self):
        import types
        import sys
        entries={'present_result':{}}
        class Registry:
            def get_all_tool_names(inner):return list(entries)
            def register(inner,**entry):
                self.assertNotIn(entry['name'],entries)
                entries[entry['name']]=entry
        registry=types.ModuleType('tools.registry');registry.registry=Registry()
        registry.no_cache_check_fn=lambda fn:fn
        with patch.dict(sys.modules,{'tools.registry':registry}):
            self.ui.ensure_tool_registered();self.ui.ensure_tool_registered()
        self.assertEqual(set(entries),{'present_result','present_evidence'})

    def resolution(self,count=1):
        from test_feishu_evidence_views import fixture
        result,pack,export=fixture(count)
        return dict(result=result,pack=pack,export=export)

    def context(self,bound,resolver):
        @contextmanager
        def binding():
            token=self.ui.CURRENT.set(bound);rt=self.ui.EVIDENCE_RESOLVER.set(resolver)
            try:yield
            finally:self.ui.EVIDENCE_RESOLVER.reset(rt);self.ui.CURRENT.reset(token)
        return binding()

    async def test_present_evidence_unavailable_without_binding_resolver_or_default_profile(self):
        args={'result_ref':'private-ref','view':'evidence'}
        self.assertTrue(hasattr(self.ui,'present_evidence'),'D2 host entry missing')
        self.assertEqual(json.loads(self.ui.present_evidence(args)),{'status':'unavailable'})
        b=self.bind()
        with self.context(b,None):self.assertEqual(json.loads(self.ui.present_evidence(args)),{'status':'unavailable'})
        from dataclasses import replace
        with self.context(replace(b,turn=replace(b.turn,profile='school')),lambda ref:self.fail('resolver called')):
            self.assertEqual(json.loads(self.ui.present_evidence(args)),{'status':'unavailable'})

    async def test_model_fields_rejected_before_resolving(self):
        b=self.bind()
        with self.context(b,lambda ref:self.fail('resolver must not see model evidence or bindings')):
            for field in ('rows','owner_ref','task_ref','items','evidence','owner','task'):
                args={'result_ref':'r','view':'evidence',field:[]}
                self.assertEqual(json.loads(self.ui.present_evidence(args))['status'],'invalid')
            for args in ({'result_ref':'r'}, {'result_ref':None,'view':'evidence'}, {'result_ref':'r','view':'invented'}):
                self.assertEqual(json.loads(self.ui.present_evidence(args))['status'],'invalid')

    async def test_resolver_lookup_and_acl_failure_do_not_echo_ref(self):
        b=self.bind()
        for exception in (LookupError,PermissionError):
            def resolver(ref):raise exception(ref)
            with self.context(b,resolver):
                value=self.ui.present_evidence({'result_ref':'private-ref','view':'evidence'})
                self.assertEqual(json.loads(value),{'status':'unavailable'})
                self.assertNotIn('private-ref',value)

    async def test_stage_final_once_and_consumed_never_resolves_again(self):
        b=self.bind();created=[];resolved=[]
        def resolver(ref):resolved.append(ref);self.assertIs(self.ui.CURRENT.get(),b);return self.resolution()
        async def send(*args):created.append(args);return dict(status='delivered',message_id='synthetic-remote')
        async def read(slot):return None
        async def update(*args):return True
        with self.context(b,resolver),patch_runtime_transport(self.ui,send,read,update):
            args={'result_ref':'r','view':'timing'}
            self.assertEqual(json.loads(self.ui.present_evidence(args)),{'status':'staged'})
            self.assertEqual(created,[])
            await self.ui.final_card(b,'事实。');await self.ui.final_card(b,'事实。')
            self.assertEqual(json.loads(self.ui.present_evidence(args)),{'status':'consumed'})
        self.assertEqual(len(created),1);self.assertEqual(len(resolved),1)
        self.assertEqual(created[0][0],'interactive')

    async def test_ordinary_reply_retains_all_small_view_facts(self):
        b=self.bind()
        with self.context(b,lambda ref:self.resolution()):
            value=json.loads(self.ui.present_evidence({'result_ref':'r','view':'original'}))
        self.assertEqual(value['status'],'ordinary_reply_required')
        for expected in ('合成原文 0','段落 1'):self.assertIn(expected,value['plain'])
        self.assertIsNone(self.ui._memory(b)['view'])

    async def test_unknown_only_reads_back_and_never_second_fallback(self):
        b=self.bind();created=[];reads=[]
        async def send(*args):created.append(args);return dict(status='unknown')
        async def read(slot):reads.append(slot);return None
        async def update(*args):return True
        with self.context(b,lambda ref:self.resolution()),patch_runtime_transport(self.ui,send,read,update):
            self.assertEqual(json.loads(self.ui.present_evidence({'result_ref':'r','view':'timing'}))['status'],'staged')
            first=await self.ui.final_card(b,'事实。')
            again=await self.ui.final_card(b,'事实。')
            from feishu_result_cards import render_result
            payload=json.dumps(render_result(self.ui._memory(b)['view']),ensure_ascii=False)
            await self.ui.deliver_once(b.store,b.turn,'interactive',payload,send,read,fallback=('text','tail'))
        self.assertEqual(first['status'],'unknown');self.assertEqual(again['status'],'unknown')
        self.assertEqual(len(created),1);self.assertEqual(len(reads),2)
        self.assertFalse(b.store.peek_delivery(b.turn).get('used_fallback',False))

    async def test_uncovered_is_host_metadata_and_summary_is_validated(self):
        b=self.bind();resolution=self.resolution(200);resolution['export']=None
        with self.context(b,lambda ref:resolution):
            value=json.loads(self.ui.present_evidence({'result_ref':'r','view':'evidence'}))
        self.assertEqual(value['status'],'staged')
        self.assertEqual(value['uncovered'],'large_table_requires_document_or_attachment')
        self.assertEqual(self.ui._memory(b)['uncovered'],value['uncovered'])

    async def test_tool_visibility_is_turn_local_and_marked_uncached(self):
        import sys
        import types
        marked=[]
        registry=types.ModuleType('tools.registry')
        def no_cache_check_fn(fn):marked.append(fn);return fn
        registry.no_cache_check_fn=no_cache_check_fn
        with patch.dict(sys.modules,{'tools.registry':registry}):spec=self.ui.evidence_tool_spec()
        self.assertEqual(spec['name'],'present_evidence');self.assertEqual(spec['toolset'],'assisthub-ui')
        self.assertIs(spec['handler'],self.ui.present_evidence)
        self.assertIn(spec['check_fn'],marked)
        self.assertFalse(spec['check_fn']())
        with self.context(self.bind(),None):self.assertTrue(spec['check_fn']())
        self.assertFalse(spec['check_fn']())
        self.assertEqual(set(spec['schema']['parameters']['properties']),{'result_ref','view'})
        self.assertFalse(spec['schema']['parameters']['additionalProperties'])

    async def test_expired_toast_mapping_keeps_existing_toasts(self):
        import concurrent.futures
        import sys
        import types
        class Adapter:
            def _on_card_action_trigger(inner,data):return None
            async def _dispatch_inbound_event(inner,event):return None
            async def send(inner,*args,**kwargs):return None
            async def edit_message(inner,*args,**kwargs):return None
            def native_task_cards_enabled(inner):return False
            async def send_native_task_card_progress(inner,*args,**kwargs):return None
            async def stop_native_task_card_progress(inner,*args,**kwargs):return None
            def _loop_accepts_callbacks(inner,loop):return True
            def _card_response(inner,card):return self.NS()
        self.ui.install_adapter(Adapter);adapter=Adapter();adapter._loop=object()
        module=types.ModuleType('lark_oapi.event.callback.model.p2_card_action_trigger')
        module.CallBackToast=self.NS
        data=self.NS(event=self.NS(action=self.NS(value={'namespace':self.ui.NAMESPACE})))
        for result,expected in [({'status':'rejected','reason':'expired'},'已过期，请重新发起'),
            ({'status':'duplicate'},'已经选过了'),({'status':'rejected'},'没送到，再点一次'),
            ({'status':'accepted'},'已接纳'),({'status':'unknown'},'正在核对，请稍候')]:
            def completed(coro,loop):
                coro.close();future=concurrent.futures.Future();future.set_result(result);return future
            with patch.dict(sys.modules,{module.__name__:module}),patch('asyncio.run_coroutine_threadsafe',completed):
                response=adapter._on_card_action_trigger(data)
            self.assertEqual(response.toast.content,expected)
