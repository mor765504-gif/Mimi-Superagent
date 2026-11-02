"""Owner UDS schedule queue admission/drain, actual Core, synthetic authority."""
import importlib.util, sqlite3, threading, time, unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from assisthub_core.core_protocol import CoreClient,CoreError
from assisthub_core.server import _RequestHandler
spec=importlib.util.spec_from_file_location('tick_fixture',Path(__file__).with_name('test_schedule_default_tick.py'))
f=importlib.util.module_from_spec(spec);spec.loader.exec_module(f)
class QueueDrain(f.DefaultTick):
    def event_id(self,title='fixture'):
        now=self.now();start=now+timedelta(minutes=4)
        return self.server.store.command('record_event',{'title':title,'starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat()},now)['event']['event_id']
    def await_closing(self):
        until=time.monotonic()+4
        while time.monotonic()<until:
            with self.server._schedule_condition:
                if self.server._schedule_stopping:return
            time.sleep(.01)
        self.fail('stop did not close admission')
    def run_thread(self,fn):
        output=[];errors=[];done=threading.Event()
        def work():
            try:output.append(fn())
            except BaseException as exc:errors.append(exc)
            finally:done.set()
        thread=threading.Thread(target=work);thread.start()
        return thread,done,output,errors
    def finish_stop(self,thread,done,errors):
        thread.join(8);self.assertTrue(done.is_set());self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
        self.holder.close();self.holder=None;self.server=None
    def test_late_queue_rejected_while_accepted_queue_drains(self):
        first=self.event_id();late=self.event_id('late');entered=threading.Event();release=threading.Event()
        original=self.server.schedule_admission.queue
        def paused(*a,**kw):
            entered.set()
            if not release.wait(8):raise RuntimeError('barrier timeout')
            return original(*a,**kw)
        try:
            with patch.object(self.server.schedule_admission,'queue',paused):
                q,qd,qr,qe=self.run_thread(lambda:self.queue(first,3600));self.assertTrue(entered.wait(5))
                st,sd,sr,se=self.run_thread(self.server.stop);self.await_closing()
                with self.assertRaises(CoreError) as error:self.queue(late,3600)
                self.assertEqual(error.exception.code,'SERVICE_UNAVAILABLE');self.assertFalse(sd.is_set())
                release.set();q.join(8);self.assertFalse(q.is_alive());self.assertEqual(qe,[]);self.assertEqual(qr[0]['status'],'queued')
                self.finish_stop(st,sd,se)
            with sqlite3.connect(self.root/'db') as db:
                self.assertEqual(db.execute('SELECT count(*) FROM schedule_native_admissions WHERE event_id=?',(first,)).fetchone()[0],1)
                self.assertEqual(db.execute('SELECT count(*) FROM schedule_native_admissions WHERE event_id=?',(late,)).fetchone()[0],0)
        finally:release.set()
    def test_committed_queue_drains_until_response_flush(self):
        eid=self.event_id();entered=threading.Event();release=threading.Event();original=_RequestHandler._respond
        def paused(handler,response):
            result=response.get('result') if isinstance(response,dict) else None
            if isinstance(result,dict) and result.get('status')=='queued' and 'job_id' in result:
                entered.set()
                if not release.wait(8):raise RuntimeError('barrier timeout')
            return original(handler,response)
        try:
            with patch.object(_RequestHandler,'_respond',paused):
                q,qd,qr,qe=self.run_thread(lambda:self.queue(eid,3600));self.assertTrue(entered.wait(5))
                st,sd,sr,se=self.run_thread(self.server.stop);self.await_closing();self.assertFalse(sd.wait(.3))
                release.set();q.join(8);self.assertFalse(q.is_alive());self.assertEqual(qe,[]);self.assertEqual(qr[0]['status'],'queued')
                self.finish_stop(st,sd,se)
        finally:release.set()
    def test_hard_exception_releases_handler_count(self):
        eid=self.event_id();entered=threading.Event();release=threading.Event()
        def crash(*a,**kw):
            entered.set()
            if not release.wait(8):raise RuntimeError('barrier timeout')
            raise KeyboardInterrupt('synthetic hard failure')
        try:
            with patch.object(self.server.schedule_admission,'queue',crash):
                q,done,result,errors=self.run_thread(lambda:self.queue(eid,3600));self.assertTrue(entered.wait(5))
                st,sd,sr,se=self.run_thread(self.server.stop);self.await_closing();self.assertFalse(sd.wait(.3))
                release.set();q.join(5);self.assertTrue(done.is_set());self.assertTrue(errors)
                self.finish_stop(st,sd,se)
        finally:release.set()
    def test_worker_and_accepted_queue_drain_without_deadlock(self):
        first=self.event_id('worker');second=self.event_id('queue')
        worker_entered=threading.Event();worker_release=threading.Event();queue_entered=threading.Event()
        original_dispatch=self.server.schedule_notifications.dispatch
        original_queue=self.server.schedule_admission.queue
        def block_dispatch(*args,**kwargs):
            worker_entered.set()
            if not worker_release.wait(8):raise RuntimeError('worker barrier timeout')
            return original_dispatch(*args,**kwargs)
        def observe_queue(*args,**kwargs):queue_entered.set();return original_queue(*args,**kwargs)
        try:
            with patch.object(self.server.schedule_notifications,'dispatch',block_dispatch):
                self.assertEqual(self.queue(first,3600)['status'],'queued');self.assertTrue(worker_entered.wait(5))
                with patch.object(self.server.schedule_admission,'queue',observe_queue):
                    q,qd,qr,qe=self.run_thread(lambda:self.queue(second,3600));self.assertTrue(queue_entered.wait(5))
                    st,sd,sr,se=self.run_thread(self.server.stop);self.await_closing();self.assertFalse(sd.wait(.3))
                    worker_release.set();q.join(8);self.assertFalse(q.is_alive());self.assertEqual(qe,[]);self.assertEqual(qr[0]['status'],'queued')
                    self.finish_stop(st,sd,se)
        finally:worker_release.set()
    def test_drain_timeout_keeps_store_open_for_explicit_handoff(self):
        eid=self.event_id();entered=threading.Event();release=threading.Event()
        original=self.server.schedule_admission.queue
        def paused(*args,**kwargs):
            entered.set()
            if not release.wait(12):raise RuntimeError('fixture barrier timeout')
            return original(*args,**kwargs)
        try:
            with patch.object(self.server.schedule_admission,'queue',paused):
                q,qd,qr,qe=self.run_thread(lambda:self.queue(eid,3600));self.assertTrue(entered.wait(5))
                st,sd,sr,se=self.run_thread(self.server.stop);self.await_closing()
                st.join(8);self.assertTrue(sd.is_set());self.assertEqual(len(se),1)
                self.assertRegex(str(se[0]),'schedule_requests_did_not_stop')
                with self.server.store._lock:self.assertEqual(self.server.store.conn.execute('SELECT 1').fetchone()[0],1)
                release.set();q.join(8);self.assertFalse(q.is_alive());self.assertEqual(qe,[]);self.assertEqual(qr[0]['status'],'queued')
            st,sd,sr,se=self.run_thread(self.server.stop);self.finish_stop(st,sd,se)
        finally:release.set()
if __name__=='__main__':unittest.main(verbosity=2)
