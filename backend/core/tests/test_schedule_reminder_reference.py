import importlib.util, json, unittest
from pathlib import Path
from assisthub_core import schedule_reminders as sch
from assisthub_core import jobs
from assisthub_core.schedule_notification import ref_for, decode_ref
from adapters.notify.ui26_notifications import NotificationError
from adapters.notify.outbox import validate_message
from unittest.mock import patch
p=Path(__file__).with_name('schedule_lease_fixture.py')
spec=importlib.util.spec_from_file_location('fixture301',p);f=importlib.util.module_from_spec(spec);spec.loader.exec_module(f)
class ReferenceContract(f.ProtectedFixture):
    def test_two_advances_exact_reminder_key(self):
        eid=self.event['event_id'];title='长😀'*2500
        with self.store.notification_fence.mutation():
            with self.store._lock:self.store.conn.execute('UPDATE events SET title=? WHERE event_id=?',(title,eid));self.store.conn.commit()
        second=self.server.schedule_admission.queue(self.native['selector'],eid,1,1800,'chat:test',f.NOW)
        key1=self.payload['key'];key2=second['key'];self.assertNotEqual(key1,key2)
        for key,job_id in ((key1,self.job_id),(key2,second['job_id'])):
            row=self.store.conn.execute('SELECT job_id,event_id,event_version FROM schedule_native_admissions WHERE reminder_key=?',(key,)).fetchone()
            self.assertEqual(tuple(row),(job_id,eid,1))
        first_mid=self.enqueue()
        message1=json.loads((self.root/'spool/new'/(first_mid+'.json')).read_text());validate_message(message1)
        result=self.step();self.assertEqual((result['status'],result['reason']),('done','enqueued'))
        row=self.store.conn.execute('SELECT result_json FROM jobs WHERE id=?',(second['job_id'],)).fetchone()
        mid2=json.loads(row['result_json'])['item']['outbox_id']
        message2=json.loads((self.root/'spool/new'/(mid2+'.json')).read_text());validate_message(message2)
        for message,key,other in ((message1,key1,key2),(message2,key2,key1)):
            content=message['body']['content'];self.assertLessEqual(len(content),4000)
            self.assertIn('截断',content);self.assertIn(key,content);self.assertNotIn(other,content)
            self.assertEqual(content,sch._outgoing_body(title,sch._instant('2026-11-01T02:00:00+00:00'),key,'chat:test'))
        self.assertNotEqual(message1['body']['content'],message2['body']['content'])
        self.assertEqual(self.store.conn.execute('SELECT title FROM events WHERE event_id=?',(eid,)).fetchone()[0],title)
        sender=f.Sender();self.consume(sender);self.assertEqual(len(sender.calls),1)
    def test_unicode_exact_boundary_and_legacy_reference(self):
        eid=self.event['event_id'];key=self.payload['key'];stamp=sch._instant('2026-11-01T02:00:00+00:00')
        ref=ref_for(eid,1,key);self.assertEqual(decode_ref(ref),[eid,1,key])
        limit=4000-len('日程提醒：')-len('（'+stamp.isoformat()+'）')
        for unit in ('😀','汉','é','\n','\\'):
            for size in (limit-2,limit-1,limit):
                title='x'+unit*size
                with self.store.notification_fence.mutation():
                    with self.store._lock:self.store.conn.execute('UPDATE events SET title=? WHERE event_id=?',(title,eid));self.store.conn.commit()
                actual=self.service.sources.resolve(f.IDENTITY,ref)['content']
                self.assertEqual(actual,sch._outgoing_body(title,stamp,key,'chat:test'))
                self.assertLessEqual(len(actual),4000);actual.encode('utf-8')
                if len(title)>limit:
                    self.assertIn(key,actual)
                else:
                    self.assertEqual(actual,'日程提醒：'+title+'（'+stamp.isoformat()+'）')
                message={'v':1,'id':'00000000-0000-4000-8000-000000000000','created_at':'2026-11-01T01:30:00+00:00','kind':'markdown','to':'chat:test','source':'fixture','dedupe_key':key,'body':{'content':actual},'sensitive':True}
                validate_message(message)
        with self.assertRaises(ValueError):sch._outgoing_body('fixture',stamp,key,'chat:'+'😀'*270000)
        legacy=ref_for(eid,1);self.assertEqual(decode_ref(legacy),[eid,1])
        self.assertIn(eid,self.service.sources.resolve(f.IDENTITY,legacy)['content'])
        with self.assertRaises(NotificationError):self.service.sources.resolve(f.IDENTITY,ref_for(eid,1,'schedule:'+'0'*64))
    def test_other_reminder_reference_rejected_at_reservation(self):
        eid=self.event['event_id'];second=self.server.schedule_admission.queue(self.native['selector'],eid,1,1800,'chat:test',f.NOW)
        with self.store.notification_fence.hold(), patch.object(jobs,'_now',return_value=f.NOW):
            job=jobs.lease(self.store,sch.JOB_KIND,60)
            admission=self.server.schedule_admission;admission.admit(job['id'],job['attempt_id']);admission.begin_effect(job['id'],job['attempt_id'])
            request=dict(reference=ref_for(eid,1,second['key']),channel_id='fixture',dedupe_key=self.payload['key'],action='notify')
            binding=(self.native['selector'],'customer','owner','session',1)
            with self.assertRaises(PermissionError):self.service.submit(f.IDENTITY,request,native_binding=binding,schedule_claim=(job['id'],job['attempt_id'],self.payload))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
if __name__=='__main__':unittest.main(verbosity=2)
