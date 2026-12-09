"""Legacy SCH scenarios exercised against protected Core UDS lease candidate.

Admission is an explicit fixture pending I-D254; never use as live host policy.
"""
import json, sqlite3, threading, unittest
from datetime import timedelta
from unittest.mock import patch
from adapters.notify.outbox import validate_message
from adapters.notify.ui26_notifications import NotificationError
from assisthub_core import jobs, schedule_reminders as sch
from assisthub_core.core_protocol import CoreError
import importlib.util
from pathlib import Path
import os, subprocess, sys, tempfile
spec=importlib.util.spec_from_file_location('schedule_lease_fixture',Path(__file__).with_name('schedule_lease_fixture.py'))
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
LeaseChecks,NOW,Sender,IDENTITY=fixture.ProtectedFixture,fixture.NOW,fixture.Sender,fixture.IDENTITY

class ReminderTests(LeaseChecks):
    def test_key_queue_and_outbox_contract(self):
        with self.store._lock:
            same=sch.queue_reminder(self.store.conn,self.event['event_id'],1,3600,'chat:test',NOW)
            alternate=sch.queue_reminder(self.store.conn,self.event['event_id'],1,1800,'chat:test',NOW)
            self.store.conn.commit()
        self.assertEqual(same['status'],'existing');self.assertEqual(same['key'],self.payload['key'])
        self.assertNotEqual(alternate['key'],same['key'])
        mid=self.enqueue();sender=Sender();self.consume(sender);self.consume(sender)
        self.assertEqual(len(sender.calls),1);self.assertEqual(self.receipt(mid,'sent')['status'],'sent')
        self.assertEqual(self.store.conn.execute('SELECT state FROM jobs WHERE id=?',(self.job_id,)).fetchone()['state'],'done')
    def test_cancel_and_reschedule_invalidate_old_jobs(self):
        mid=self.enqueue()
        staged=self.store.command('stage_action',{'action_type':'move_event','target':'calendar','payload':{
            'event_id':self.event['event_id'],'new_starts_at':'2026-11-01T04:00:00+00:00',
            'new_ends_at':'2026-11-01T05:00:00+00:00'}},NOW)['action']
        self.assertTrue(self.store.command('approve_action',{'id':staged['id']},NOW)['applied'])
        self.assertTrue(self.store.command('execute_approved_action',{'id':staged['id']},NOW)['applied'])
        sender=Sender();self.consume(sender);self.assertEqual(sender.calls,[])
        self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')
        self.assertNotEqual(self.store.conn.execute('SELECT version FROM events WHERE event_id=?',(self.event['event_id'],)).fetchone()['version'],self.payload['version'])
        with self.store._lock:
            item=sch.queue_reminder(self.store.conn,self.event['event_id'],2,3600,'chat:test',NOW)
            row=self.store.conn.execute('SELECT payload_json FROM jobs WHERE dedupe_key=?',(item['key'],)).fetchone();self.store.conn.commit()
        self.assertNotEqual(item['key'],self.payload['key'])
        self.assertGreater(sch._instant(self.store.conn.execute('SELECT run_after FROM jobs WHERE dedupe_key=?',(item['key'],)).fetchone()['run_after']),NOW)
        before=self.store.command('cancel_event',{'event_id':self.event['event_id'],'expected_version':2},NOW)
        self.assertTrue(before['applied'])
        with self.store._lock:
            item=sch.queue_reminder(self.store.conn,self.event['event_id'],3,3600,'chat:test',NOW)
        self.assertEqual(item['status'],'inactive')
    def test_restart_and_ambiguous_outcome_never_resend(self):
        mid=self.enqueue();sender=Sender(ambiguous=True);self.consume(sender)
        self.assertEqual(len(sender.calls),1);self.assertEqual(self.receipt(mid,'failed')['status'],'delivery_unknown')
        code='''import asyncio,json,sys
from types import SimpleNamespace
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
class A:
 def __init__(self): self.is_connected=True; self._ws=SimpleNamespace(closed=False); self.calls=0
 async def _send_proactive_markdown(self,chat,content): self.calls+=1; return {'errcode':0,'headers':{'req_id':'unexpected'}}
a=A();asyncio.run(OutboxConsumer(sys.argv[1],lambda:a).process_once());print(json.dumps(a.calls))
'''
        env={'PATH':os.defpath,'TMPDIR':os.environ.get('TMPDIR',tempfile.gettempdir()),'PYTHONDONTWRITEBYTECODE':'1',
             'PYTHONNOUSERSITE':'1','PYTHONPATH':os.environ['PYTHONPATH'],
             'ASSISTHUB_CORE_HOST_SOCKET':str(self.root/'host.sock'),'ASSISTHUB_DB_PATH':str(self.root/'db')}
        child=subprocess.run([sys.executable,'-B','-c',code,str(self.root/'spool')],env=env,
            stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=10)
        self.assertEqual(child.returncode,0,child.stderr);self.assertEqual(json.loads(child.stdout),0)
    def test_quiet_overnight_and_expiry(self):
        self.quiet=('22:00','10:00','Asia/Shanghai');first=self.step()
        self.assertEqual(first['reason'],'quiet')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
        self.now=NOW+timedelta(hours=2)
        result=self.step();self.assertEqual((result['status'],result['reason']),('done','expired'))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
    def test_zero_advance_can_fire_at_start(self):
        with self.store._lock:
            self.store.conn.execute("UPDATE jobs SET state='done' WHERE id=?",(self.job_id,))
            self.store.conn.commit()
        result=self.server.schedule_admission.queue(self.native['selector'],self.event['event_id'],1,0,'chat:test',NOW)
        row=self.store.conn.execute('SELECT id FROM jobs WHERE dedupe_key=?',(result['key'],)).fetchone()
        self.job_id=row['id'];self.now=NOW+timedelta(minutes=30)
        mid=self.enqueue();sender=Sender();self.consume(sender)
        self.assertEqual(len(sender.calls),1);self.assertEqual(self.receipt(mid,'sent')['status'],'sent')
    def test_validation_and_tampering(self):
        with self.assertRaises(ValueError): sch.reminder_key(self.event['event_id'],True,3600,'chat:test')
        with self.store._lock:
            with self.assertRaises(ValueError):sch.queue_reminder(self.store.conn,self.event['event_id'],1,3600,'chat:',NOW)
            corrupted=dict(self.payload,channel='chat:other')
            self.store.conn.execute('UPDATE jobs SET payload_json=? WHERE id=?',(json.dumps(corrupted),self.job_id));self.store.conn.commit()
        self.assertEqual(self.step()['status'],'uncertain')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
    def test_long_title_fits_real_outbox_and_preserves_event(self):
        title='长'*4000
        with self.store.notification_fence.mutation():
            with self.store._lock:self.store.conn.execute('UPDATE events SET title=? WHERE event_id=?',(title,self.event['event_id']));self.store.conn.commit()
        mid=self.enqueue();message=json.loads((self.root/'spool/new'/(mid+'.json')).read_text());validate_message(message)
        self.assertEqual(len(message['body']['content']),4000);self.assertIn('截断',message['body']['content']);self.assertIn(self.payload['key'],message['body']['content'])
        self.assertEqual(self.store.conn.execute('SELECT title FROM events WHERE event_id=?',(self.event['event_id'],)).fetchone()[0],title)
        sender=Sender();self.consume(sender);self.consume(sender);self.assertEqual(len(sender.calls),1)
    def test_invalid_payload_rejected_before_reservation(self):
        for channel in ('chat:','chat: trailing '):
            with self.store._lock:
                with self.assertRaises(ValueError):sch.queue_reminder(self.store.conn,self.event['event_id'],1,3600,channel,NOW)
        channel='chat:'+'x'*1100000;payload=dict(self.payload,channel=channel)
        payload['key']=sch.reminder_key(self.event['event_id'],1,3600,channel)
        with self.store._lock:self.store.conn.execute('UPDATE jobs SET payload_json=? WHERE id=?',(json.dumps(payload),self.job_id));self.store.conn.commit()
        self.assertEqual(self.step()['status'],'uncertain');self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
    def test_invalid_title_rejected_before_reservation(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with self.store._lock:
                self.store.conn.execute('UPDATE events SET title=NULL WHERE event_id=?',(self.event['event_id'],))
        with self.assertRaises(NotificationError):self.service.sources.render(IDENTITY,self.event['event_id'],1,(1,'confirmed','2026-11-01T02:00:00+00:00',None))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)

class LeaseExpiryChecks(LeaseChecks):
    def test_direct_lease_waits_for_shared_fence(self):
        entered=threading.Event();done=threading.Event();out=[]
        def competitor():
            entered.set()
            with self.store.notification_fence.hold():
                with patch.object(jobs,'_now',return_value=NOW):out.append(jobs.lease(self.store,sch.JOB_KIND,60))
            done.set()
        with self.assertRaisesRegex(PermissionError,'schedule_lease_requires_effect_fence'):
            jobs.lease(self.store,sch.JOB_KIND,60)
        with self.store.notification_fence.hold():
            t=threading.Thread(target=competitor);t.start();self.assertTrue(entered.wait(3));self.assertFalse(done.wait(.25))
        t.join(5);self.assertFalse(t.is_alive());self.assertEqual(out[0]['id'],self.job_id)
    def test_expired_attempt_takeover_fences_completion(self):
        with self.store.notification_fence.hold():
            with patch.object(jobs,'_now',return_value=NOW):first=jobs.lease(self.store,sch.JOB_KIND,60)
            with patch.object(jobs,'_now',return_value=NOW+timedelta(seconds=61)):
                second=jobs.lease(self.store,sch.JOB_KIND,60)
                with self.assertRaises(jobs.StaleAttemptError):jobs.complete(self.store,self.job_id,first['attempt_id'],{'status':'stale'})
        self.assertNotEqual(first['attempt_id'],second['attempt_id'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
    def test_crash_after_reserve_holds_unknown_no_replay(self):
        worker=self.server.schedule_worker;finish=worker._finish
        def crash(*args,**kwargs): raise RuntimeError('fixture crash after publication')
        worker._finish=crash
        with self.assertRaises(CoreError):self.step()
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],1)
        self.assertEqual(len(list((self.root/'spool/new').glob('*.json'))),1)
        worker._finish=finish;self.now=NOW+timedelta(seconds=61)
        result=self.step();self.assertEqual(result['status'],'idle')
        self.assertEqual(self.store.conn.execute('SELECT state FROM jobs WHERE id=?',(self.job_id,)).fetchone()['state'],'uncertain')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],1)
        self.assertEqual(len(list((self.root/'spool/new').glob('*.json'))),1)
    def test_expiry_during_fenced_dispatch_completes_without_takeover(self):
        original=self.host.dispatch
        def delayed(*args,**kwargs):
            result=original(*args,**kwargs);self.now=NOW+timedelta(seconds=61);return result
        with patch.object(self.host,'dispatch',delayed):
            result=self.step()
        self.assertEqual((result['status'],result['reason']),('done','enqueued'))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],1)

class AdmissionNegativeTests(LeaseChecks):
    def test_channel_revocation_no_effect(self):
        mid=self.enqueue()
        result=self.connections.action(IDENTITY,{'source':'wecom','operation':'disconnect','request_key':'off','expected_version':1})
        self.assertEqual(result['status'],'PASS')
        sender=Sender();self.consume(sender);self.assertEqual(sender.calls,[])
        self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')
    def test_native_revocation_no_effect(self):
        mid=self.enqueue(); stop=fixture.event('stop-1','/stop'); payload={'binding':self.native}
        signed=fixture.TurnSigner(self.key,owner='owner',chat='chat').issue(stop,'material_revoke',payload)
        self.assertTrue(self.holder.material_authority('revoke',{'payload':payload,'credential':signed})['revoked'])
        sender=Sender();self.consume(sender);self.assertEqual(sender.calls,[])
        self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')
    def test_policy_revocation_no_effect(self):
        mid=self.enqueue();self.authority.replace(fixture.AuthoritySnapshot('owner',True,()))
        sender=Sender();self.consume(sender);self.assertEqual(sender.calls,[])
        self.assertEqual(self.receipt(mid,'failed')['status'],'rejected')
    def test_unbound_legacy_job_retained_without_resend(self):
        with self.store._lock:
            self.store.conn.execute("UPDATE jobs SET state='done' WHERE id=?",(self.job_id,))
            legacy=sch.queue_reminder(self.store.conn,self.event['event_id'],1,3599,'chat:test',NOW)
            row=self.store.conn.execute('SELECT id,payload_json FROM jobs WHERE dedupe_key=?',(legacy['key'],)).fetchone()
            self.store.conn.commit()
        legacy_journal=self.root/'legacy.sqlite'
        legacy_conn=sqlite3.connect(legacy_journal)
        legacy_conn.execute('CREATE TABLE delivery (key TEXT PRIMARY KEY,state TEXT,outbox_id TEXT)')
        legacy_conn.execute('INSERT INTO delivery VALUES (?,?,?)',(legacy['key'],'UNKNOWN',None));legacy_conn.commit()
        self.addCleanup(legacy_conn.close)
        self.now=NOW+timedelta(seconds=2)
        before=row['payload_json'];result=self.step()
        self.assertEqual((result['status'],result['reason']),('uncertain','trusted_binding_or_legacy_status_unavailable'))
        row=self.store.conn.execute('SELECT state,payload_json FROM jobs WHERE id=?',(row['id'],)).fetchone()
        self.assertEqual((row['state'],row['payload_json']),('uncertain',before))
        self.assertEqual(legacy_conn.execute('SELECT state,outbox_id FROM delivery WHERE key=?',(legacy['key'],)).fetchone(),('UNKNOWN',None))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
    def test_cancel_before_worker_has_no_reservation(self):
        self.assertTrue(self.store.command('cancel_event',{'event_id':self.event['event_id'],'expected_version':1},NOW)['applied'])
        self.assertEqual(self.step()['status'],'uncertain')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
        self.assertEqual(list((self.root/'spool/new').glob('*.json')),[])

if __name__ == '__main__': unittest.main(verbosity=2)
