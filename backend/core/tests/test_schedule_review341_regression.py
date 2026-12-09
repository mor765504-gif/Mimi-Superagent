import importlib.util,threading,time
from unittest.mock import patch
from datetime import timedelta
spec=importlib.util.spec_from_file_location('fixture333',str(__import__('pathlib').Path(__file__).with_name('test_schedule_default_tick.py')))
f=importlib.util.module_from_spec(spec);spec.loader.exec_module(f)
class Review341(f.DefaultTick):
 def test_stop_waits_for_inflight_queue_handler(self):
  now=self.now();start=now+timedelta(minutes=4)
  eid=self.server.store.command('record_event',{'title':'fixture','starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat()},now)['event']['event_id']
  entered=threading.Event();release=threading.Event();stopped=threading.Event();errors=[];result=[]
  original=self.server.schedule_admission.queue
  def paused(*a,**kw):
   entered.set()
   if not release.wait(8):raise RuntimeError('barrier timeout')
   return original(*a,**kw)
  def queue():
   try:result.append(self.queue(eid,3600))
   except BaseException as e:errors.append(('queue',type(e).__name__,str(e)))
  def stop():
   try:self.server.stop()
   except BaseException as e:errors.append(('stop',type(e).__name__,str(e)))
   finally:stopped.set()
  try:
   with patch.object(self.server.schedule_admission,'queue',paused):
    t=threading.Thread(target=queue);t.start();self.assertTrue(entered.wait(5))
    s=threading.Thread(target=stop);s.start()
    prematurely=stopped.wait(3)
    release.set();t.join(8);s.join(8)
   self.holder.close();self.holder=None;self.server=None
   self.assertFalse(prematurely,f'stop completed before in-flight queue was released; results={result}; errors={errors}')
  finally:release.set()
 def test_stop_drains_queue_after_commit_before_reply(self):
  import sqlite3
  now=self.now();start=now+timedelta(minutes=4)
  eid=self.server.store.command('record_event',{'title':'fixture','starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat()},now)['event']['event_id']
  entered=threading.Event();release=threading.Event();stopped=threading.Event();errors=[];result=[]
  original=self.server.schedule_admission.queue
  def paused(*a,**kw):
   value=original(*a,**kw);entered.set()
   if not release.wait(8):raise RuntimeError('barrier timeout')
   return value
  def queue():
   try:result.append(self.queue(eid,3600))
   except BaseException as e:errors.append(('queue',type(e).__name__,str(e)))
  def stop():
   try:self.server.stop()
   except BaseException as e:errors.append(('stop',type(e).__name__,str(e)))
   finally:stopped.set()
  try:
   with patch.object(self.server.schedule_admission,'queue',paused):
    t=threading.Thread(target=queue);t.start();self.assertTrue(entered.wait(5))
    s=threading.Thread(target=stop);s.start();prematurely=stopped.wait(3)
    release.set();t.join(8);s.join(8)
   self.holder.close();self.holder=None;self.server=None
   with sqlite3.connect(self.root/'db') as db:
    rows=db.execute('SELECT j.state,b.state FROM jobs j JOIN schedule_native_admissions b ON j.id=b.job_id WHERE b.event_id=?',(eid,)).fetchall()
   self.assertFalse(prematurely,f'stop completed during committed queue; durable={rows}; result={result}; errors={errors}')
  finally:release.set()
class DefaultUnconfigured(__import__('unittest').TestCase):
 def test_plain_coreserver_has_no_scheduler_ports(self):
  import tempfile
  from pathlib import Path
  from assisthub_core.server import CoreServer
  from assisthub_core.core_protocol import CoreClient,CoreError
  with tempfile.TemporaryDirectory(prefix='plain341-') as d:
   p=Path(d);server=CoreServer(p/'db',p/'blobs',p/'sock',host_socket_path=p/'host.sock',service_scopes={})
   server.start()
   try:
    self.assertIsNone(getattr(server,'schedule_worker',None));self.assertIsNone(getattr(server,'_schedule_thread',None))
    with self.assertRaises(CoreError) as exc:CoreClient(p/'host.sock').call('ui26_schedule_worker',{'operation':'step','args':{}})
    self.assertEqual(exc.exception.code,'SERVICE_UNAVAILABLE')
   finally:server.stop()

if __name__ == '__main__': __import__('unittest').main(verbosity=2)
