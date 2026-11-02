import importlib.util,json,unittest
from pathlib import Path
from datetime import timedelta
from unittest.mock import patch
import os, select, subprocess, sys, threading
from assisthub_core import schedule_reminders as sch
from assisthub_core import jobs
from assisthub_core.schedule_notification import ref_for
from adapters.notify.ui26_notifications import NotificationError
path=Path(__file__).with_name('schedule_lease_fixture.py')
spec=importlib.util.spec_from_file_location('sch283_fixture',path)
f=importlib.util.module_from_spec(spec);spec.loader.exec_module(f)
class ReservationBoundary(f.ProtectedFixture):
    def begin(self):
        with patch.object(jobs,'_now',return_value=f.NOW):job=jobs.lease(self.store,sch.JOB_KIND,60)
        admission=self.server.schedule_admission
        admission.admit(job['id'],job['attempt_id']);admission.begin_effect(job['id'],job['attempt_id'])
        return job
    def request(self):
        return dict(reference=ref_for(self.event['event_id'],1),channel_id='fixture',dedupe_key=self.payload['key'],action='notify')
    def binding(self):
        return (self.native['selector'],'customer','owner','session',1)
    def zero(self):
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
        self.assertEqual(list((self.root/'spool/new').glob('*.json')),[])
    def test_unbound_direct_host_denied(self):
        with self.store._lock:
            queued=sch.queue_reminder(self.store.conn,self.event['event_id'],1,3599,'chat:test',f.NOW)
            row=self.store.conn.execute('SELECT id,payload_json FROM jobs WHERE dedupe_key=?',(queued['key'],)).fetchone();self.store.conn.commit()
        self.assertIsNone(self.store.conn.execute('SELECT 1 FROM schedule_native_admissions WHERE job_id=?',(row['id'],)).fetchone())
        try: self.host.dispatch(self.native['selector'],json.loads(row['payload_json']),f.NOW)
        except (PermissionError,ValueError):pass
        self.zero()
    def test_direct_service_and_producer_without_claim_denied(self):
        with self.assertRaises(PermissionError):self.service.submit(f.IDENTITY,self.request(),native_binding=self.binding())
        with self.assertRaises(PermissionError):self.service._submit_fenced(f.IDENTITY,self.request(),native_binding=self.binding())
        with self.assertRaises(PermissionError):self.producer.dispatch(self.payload,f.NOW,f.IDENTITY,'fixture',self.binding())
        self.zero()
    def test_forged_attempt_and_profile_denied_at_transaction(self):
        with self.store.notification_fence.hold():
            job=self.begin();claim=(job['id'],job['attempt_id'],self.payload)
            forged=dict(f.IDENTITY,profile='other')
            with self.assertRaises((PermissionError,NotificationError)):self.service._submit_fenced(forged,self.request(),native_binding=self.binding(),schedule_claim=claim)
            with self.store._lock:
                self.store.conn.execute('BEGIN IMMEDIATE')
                try:
                    with self.assertRaises(PermissionError):
                        self.server.schedule_admission.verify_reservation_locked(job['id'],job['attempt_id'],self.payload,self.binding(),forged,'fixture',self.request()['reference'],'chat:test')
                finally:self.store.conn.rollback()
            with self.store._lock:self.store.conn.execute("UPDATE jobs SET attempt_id='stolen' WHERE id=?",(job['id'],))
            with self.assertRaises(PermissionError):self.service._submit_fenced(f.IDENTITY,self.request(),native_binding=self.binding(),schedule_claim=claim)
        self.zero()
    def test_expired_claim_denied_at_transaction(self):
        with self.store.notification_fence.hold():
            job=self.begin();self.server.schedule_admission.clock=lambda:f.NOW+timedelta(seconds=61)
            with self.assertRaises(PermissionError):self.service._submit_fenced(f.IDENTITY,self.request(),native_binding=self.binding(),schedule_claim=(job['id'],job['attempt_id'],self.payload))
        self.zero()
    def test_reacquired_fence_cannot_reuse_claim(self):
        with self.store.notification_fence.hold():job=self.begin()
        with self.store.notification_fence.hold():
            with self.assertRaises(PermissionError):self.service.submit(f.IDENTITY,self.request(),native_binding=self.binding(),schedule_claim=(job['id'],job['attempt_id'],self.payload))
        self.zero()
    def test_expiry_before_reservation_and_cross_process_takeover(self):
        code='''import sys,json
from assisthub_core.core_protocol import CoreClient
print('READY',flush=True);sys.stdin.readline()
print(json.dumps(CoreClient(sys.argv[1]).call('ui26_schedule_worker',{'operation':'step','args':{}})),flush=True)
'''
        child=subprocess.Popen([sys.executable,'-B','-u','-c',code,str(self.root/'host.sock')],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=os.environ.copy())
        self.addCleanup(lambda: child.poll() is None and child.kill())
        self.assertEqual(child.stdout.readline().strip(),'READY')
        entered=threading.Event();release=threading.Event();out=[];errors=[];original=self.host.dispatch
        def paused(*args,**kwargs):
            entered.set()
            if not release.wait(8):raise RuntimeError('fixture barrier timeout')
            return original(*args,**kwargs)
        def run():
            try:out.append(self.step())
            except Exception as exc:errors.append(repr(exc))
        try:
            with patch.object(self.host,'dispatch',paused):
                thread=threading.Thread(target=run);thread.start();self.assertTrue(entered.wait(5))
                self.now=f.NOW+timedelta(seconds=120)
                child.stdin.write('go\n');child.stdin.flush()
                self.assertFalse(select.select([child.stdout],[],[],.3)[0])
                release.set();thread.join(8);self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
            stdout,stderr=child.communicate(timeout=8);self.assertEqual(child.returncode,0,stderr)
            self.assertEqual(json.loads(stdout)['status'],'idle')
            self.assertEqual(out[0]['status'],'uncertain');self.zero()
        finally:release.set()
if __name__=='__main__':unittest.main(verbosity=2)
