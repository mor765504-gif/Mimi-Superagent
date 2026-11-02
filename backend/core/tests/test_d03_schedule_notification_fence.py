"""Private candidate: actual Core Store, UDS and outbox; synthetic host and ACK."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from adapters.notify.ui26_notifications import NotificationService, ReservedOutbox, TrustedChannels
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.ui26_connections import ConnectionService
from assisthub_core import schedule_reminders as sch
from assisthub_core.core_protocol import CoreClient, CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, FencedAuthorityPort, Grant
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import event, material
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from assisthub_core.schedule_notification import ScheduleProducer, ScheduleSources, ScheduleHost

NOW = datetime(2026,11,1,1,30,tzinfo=timezone.utc)
IDENTITY = {'authenticated':True,'principal':'owner','profile':'secretary-school','allowed_sessions':['session']}

class Source:
    active = True
    def observe(self):
        return {'configured':True,'authorized':True,'healthy':True,'target':'bot',
                'permissions':['receive'],'lifecycle_enabled':self.active}
    def activate(self, value): self.active=value

class Fallback:
    def resolve(self, identity, ref): raise AssertionError('unexpected fallback')

class Sender:
    is_connected=True
    _ws=SimpleNamespace(closed=False)
    def __init__(self, *, ambiguous=False, entered=None, release=None):
        self.calls=[]; self.ambiguous=ambiguous; self.entered=entered; self.release=release
    async def _send_proactive_markdown(self, chat, content):
        self.calls.append((chat,content))
        if self.entered is not None:
            self.entered.set()
            if not await asyncio.to_thread(self.release.wait, 8): raise RuntimeError('fixture timeout')
        if self.ambiguous: raise RuntimeError('unknown ACK fixture')
        return {'errcode':0,'headers':{'req_id':'fake-ack'}}

# Reuse the secure real-admission fixture; each existing test still executes.
import importlib.util
_spec=importlib.util.spec_from_file_location('schedule_lease_fixture',Path(__file__).with_name('schedule_lease_fixture.py'))
_f=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_f)
class IntegratedFence(_f.ProtectedFixture):
    def test_unconfigured_delivery_never_reserves(self):
        from adapters.notify.ui26_notifications import NotificationError
        old=self.server.notification_delivery.port
        self.server.notification_delivery.port=None
        try:
            result=self.step()
            self.assertEqual((result['status'],result['reason']),('uncertain','dispatch_or_binding_unknown'))
            with self.store._lock:
                self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
        finally:self.server.notification_delivery.port=old

    def test_generic_uds_submit_cannot_claim_schedule_namespace(self):
        from adapters.notify.ui26_notifications import NotificationHost
        from assisthub_core.schedule_notification import ref_for
        host=NotificationHost(self.service,lambda selector:IDENTITY,native_bindings=self.bindings)
        self.server.services.bind_ui26('ui26_notifications',host.call)
        req=dict(selector=self.native['selector'],operation='submit',payload=dict(
            reference=ref_for(self.event['event_id'],self.event['version']),channel_id='fixture',
            dedupe_key='forged',action='notify'))
        result=CoreClient(self.root/'host.sock').call('ui26_notifications',req)
        self.assertEqual(result['notification_error']['code'],'reserved_schedule_reference')
        with self.store._lock:
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)

    def test_cancel_before_consumer_has_no_effect(self):
        mid=self.enqueue()
        self.assertTrue(self.store.command('cancel_event',{'event_id':self.event['event_id'],'expected_version':1},NOW)['applied'])
        sender=Sender(); self.consume(sender); self.consume(sender)
        self.assertEqual(sender.calls,[]); self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')

    def test_real_approved_move_before_consumer_has_no_effect(self):
        mid=self.enqueue()
        staged=self.store.command('stage_action',{'action_type':'move_event','target':'calendar','payload':{
            'event_id':self.event['event_id'],'new_starts_at':'2026-11-01T04:00:00+00:00',
            'new_ends_at':'2026-11-01T05:00:00+00:00'}},NOW)['action']
        self.assertTrue(self.store.command('approve_action',{'id':staged['id']},NOW)['applied'])
        self.assertTrue(self.store.command('execute_approved_action',{'id':staged['id']},NOW)['applied'])
        self.assertEqual(self.store.conn.execute('SELECT version FROM events WHERE event_id=?',(self.event['event_id'],)).fetchone()[0],2)
        sender=Sender(); self.consume(sender); self.assertEqual(sender.calls,[])
        self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')

    def test_channel_disconnect_before_consumer_has_no_effect(self):
        mid=self.enqueue()
        result=self.connections.action(IDENTITY,{'source':'wecom','operation':'disconnect','request_key':'off','expected_version':1})
        self.assertEqual(result['status'],'PASS')
        sender=Sender(); self.consume(sender); self.assertEqual(sender.calls,[])
        self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')

    def test_visibility_withdrawn_before_consumer_has_no_effect(self):
        mid=self.enqueue()
        with self.store.notification_fence.mutation(): self.visible=False
        sender=Sender(); self.consume(sender); self.assertEqual(sender.calls,[])
        self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')

    def test_ordinary_outbox_is_not_classified_as_schedule_notification(self):
        from adapters.notify.outbox import WecomOutboxNotifier
        mid=WecomOutboxNotifier(self.root/'spool',source='ordinary').send_markdown('ordinary',to='chat:test')
        self.assertFalse(CoreClient(self.root/'host.sock').notification_lookup(mid))
        sender=Sender(); self.consume(sender)
        self.assertEqual(len(sender.calls),1); self.assertEqual(self.receipt(mid,'sent')['status'],'sent')

    def test_legal_ack_once_and_unknown_not_retried(self):
        mid=self.enqueue(); sender=Sender(); self.consume(sender); self.consume(sender)
        self.assertEqual(len(sender.calls),1); self.assertEqual(self.receipt(mid,'sent')['remote_receipt_id'],'fake-ack')
        # A distinct reservation in a fresh isolated test is exercised below;
        # this assertion ensures reconstruction doesn't replay an acknowledged item.

    def test_unknown_outcome_not_retried(self):
        mid=self.enqueue(); first=Sender(ambiguous=True); self.consume(first)
        self.assertEqual(len(first.calls),1); self.assertEqual(self.receipt(mid,'failed')['status'],'delivery_unknown')
        code='''import asyncio,json,sys
from types import SimpleNamespace
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
class A:
 def __init__(self): self.is_connected=True; self._ws=SimpleNamespace(closed=False); self.calls=0
 async def _send_proactive_markdown(self,chat,content): self.calls+=1; return {'errcode':0,'headers':{'req_id':'unexpected'}}
a=A(); asyncio.run(OutboxConsumer(sys.argv[1],lambda:a).process_once()); print(json.dumps(a.calls))
'''
        env={'PATH':os.defpath,'TMPDIR':os.environ.get('TMPDIR',tempfile.gettempdir()),'PYTHONDONTWRITEBYTECODE':'1',
             'PYTHONNOUSERSITE':'1','PYTHONPATH':os.environ.get('PYTHONPATH',os.pathsep.join(p for p in sys.path if p)),
             'ASSISTHUB_CORE_HOST_SOCKET':str(self.root/'host.sock'),'ASSISTHUB_DB_PATH':str(self.root/'db')}
        child=subprocess.run([sys.executable,'-B','-c',code,str(self.root/'spool')],env=env,
            stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=10)
        self.assertEqual(child.returncode,0,child.stderr); self.assertEqual(json.loads(child.stdout),0)

    def test_inactive_native_authority_cannot_reserve(self):
        from adapters.notify.ui26_notifications import NotificationError
        self.authority.replace(AuthoritySnapshot('owner',False,()))
        self.assertEqual(self.step()['status'],'uncertain')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)

    def test_quiet_window_does_not_reserve(self):
        self.quiet=('00:00','23:00','UTC')
        result=self.step()
        self.assertEqual((result['status'],result['reason']),('queued','quiet'))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)

    def test_revoked_native_source_before_consumer_has_no_effect(self):
        mid=self.enqueue(); stop=event('stop-1','/stop'); payload={'binding':self.native}
        signed=TurnSigner(self.key,owner='owner',chat='chat').issue(stop,'material_revoke',payload)
        self.assertTrue(self.holder.material_authority('revoke',{'payload':payload,'credential':signed})['revoked'])
        sender=Sender(); self.consume(sender); self.assertEqual(sender.calls,[])
        self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')

    def test_all_identified_event_write_entrypoints_enter_the_same_fence(self):
        from contextlib import contextmanager
        commands={
            'record_event':{'title':'other','starts_at':'2026-11-02T02:00:00+00:00','ends_at':'2026-11-02T03:00:00+00:00'},
            'confirm_event':{'event_id':self.event['event_id']},
            'cancel_event':{'event_id':self.event['event_id'],'expected_version':1},
            'plan_schedule':{},'execute_approved_action':{'id':'missing'},
            'sync_source_events':{},'sync_timetable':{},'sync_email_items':{},
            'apply_interpretation':{},'apply_mail_interpretation':{},
        }
        original=self.store.notification_fence.mutation
        for name,args in commands.items():
            with self.subTest(name=name):
                reached=threading.Event(); done=threading.Event(); errors=[]
                @contextmanager
                def observed():
                    reached.set()
                    with original(): yield
                def command():
                    try: self.store.command(name,args,NOW)
                    except Exception as exc: errors.append(type(exc).__name__)
                    finally: done.set()
                with self.store.notification_fence.hold():
                    with patch.object(self.store.notification_fence,'mutation',observed):
                        thread=threading.Thread(target=command,daemon=True); thread.start()
                        self.assertTrue(reached.wait(5), 'command did not enter shared fence')
                        self.assertFalse(done.wait(.1), 'command passed held fence')
                thread.join(8); self.assertFalse(thread.is_alive())

    def test_unrelated_task_command_is_not_globally_fenced(self):
        completed=threading.Event(); result=[]
        def task():
            try: result.append(self.store.command('record_task',{'title':'independent'},NOW))
            finally: completed.set()
        with self.store.notification_fence.hold():
            thread=threading.Thread(target=task,daemon=True); thread.start()
            self.assertTrue(completed.wait(3))
        thread.join(5); self.assertTrue(result[0]['applied'])

    def test_planner_computes_outside_fence_then_waits_before_apply(self):
        from assisthub_core import events
        computed=threading.Event(); done=threading.Event(); results=[]; errors=[]
        original=events.compute_plan_schedule
        def observed(snapshot):
            value=original(snapshot); computed.set(); return value
        def run():
            try: results.append(self.store.command('plan_schedule',{},NOW))
            except Exception as exc: errors.append(repr(exc))
            finally: done.set()
        with self.store.notification_fence.hold():
            with patch.object(events,'compute_plan_schedule',observed):
                worker=threading.Thread(target=run,daemon=True); worker.start()
                self.assertTrue(computed.wait(5),'pure planner computation did not complete')
                self.assertFalse(done.wait(.2),'planner applied while effect fence was held')
        worker.join(8); self.assertFalse(worker.is_alive()); self.assertFalse(errors)
        self.assertIsInstance(results[0],dict)

    def test_failed_event_command_releases_fence_and_rolls_back(self):
        before=tuple(self.store.conn.execute('SELECT version,status FROM events WHERE event_id=?',(self.event['event_id'],)).fetchone())
        with self.assertRaises(Exception):
            self.store.command('record_event',{'title':'invalid','starts_at':'bad','ends_at':'bad'},NOW)
        after=tuple(self.store.conn.execute('SELECT version,status FROM events WHERE event_id=?',(self.event['event_id'],)).fetchone())
        self.assertEqual(before,after)
        self.assertTrue(self.store.command('cancel_event',{'event_id':self.event['event_id'],'expected_version':1},NOW)['applied'])

    def test_cancel_cannot_cross_inflight_protected_effect(self):
        mid=self.enqueue(); entered=threading.Event(); release=threading.Event(); completed=threading.Event(); result=[]; errors=[]
        sender=Sender(entered=entered,release=release)
        def drain():
            try: self.consume(sender)
            except BaseException as exc: errors.append(exc)
        def cancel():
            try: result.append(self.store.command('cancel_event',{'event_id':self.event['event_id'],'expected_version':1},NOW))
            finally: completed.set()
        consumer=threading.Thread(target=drain,daemon=True); writer=threading.Thread(target=cancel,daemon=True)
        try:
            consumer.start(); self.assertTrue(entered.wait(8)); writer.start()
            self.assertFalse(completed.wait(.3),'cancel committed while final delivery lease was held')
        finally:
            release.set(); consumer.join(10)
            if writer.ident is not None: writer.join(10)
        self.assertFalse(consumer.is_alive()); self.assertFalse(writer.is_alive()); self.assertFalse(errors)
        self.assertTrue(result[0]['applied']); self.assertEqual(len(sender.calls),1)
        self.assertEqual(self.receipt(mid,'sent')['status'],'sent')

if __name__=='__main__': unittest.main(verbosity=2)
