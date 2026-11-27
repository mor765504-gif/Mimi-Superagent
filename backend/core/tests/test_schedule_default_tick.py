"""Configured Core startup + normal UDS queue/tick; synthetic authority and fake ACKs."""
import asyncio,json,os,sqlite3,tempfile,time,unittest,threading
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from adapters.notify.outbox import validate_message
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from assisthub_core import jobs,schedule_reminders as sch
from assisthub_core.core_protocol import CoreClient,CoreError,CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import event,material
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.mimi_cli.ui26_host import compose

IDENTITY={'authenticated':True,'principal':'owner','profile':'secretary-school','allowed_sessions':['session']}
class Source:
    active=True
    def observe(self):return {'configured':True,'authorized':True,'healthy':True,'target':'bot','permissions':['receive'],'lifecycle_enabled':self.active}
    def activate(self,value):self.active=value
class Sender:
    is_connected=True;_ws=SimpleNamespace(closed=False)
    def __init__(self, ambiguous=False):self.calls=[];self.ambiguous=ambiguous
    async def _send_proactive_markdown(self,chat,content):
        self.calls.append((chat,content))
        if self.ambiguous:raise RuntimeError('synthetic ambiguous ack')
        return {'errcode':0,'headers':{'req_id':'fake-ack'}}
class DefaultTick(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='sch333-');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.key=b'x'*32;self.source=Source();self.now=lambda:datetime.now(timezone.utc)
        self.identity=dict(IDENTITY);self._start()
    def _start(self):
        r=self.root
        self.server=CoreServer(r/'db',r/'blobs',r/'core.sock',host_socket_path=r/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(self.key,owner='owner',chat='chat'))
        self.bindings=self.server.install_native_enterprise_bindings();store=self.server.store
        with store._lock:
            store.conn.execute('INSERT OR IGNORE INTO ui26_source_bindings VALUES (?,?,?,?,?,?)',('owner','secretary-school','wecom','bot',1,1));store.conn.commit()
        self.services=compose(self.server.services,lab_root=r,identity_for=lambda selector:self.identity,
            native_for=lambda identity:None,u01_request=lambda *args:None,
            source_objects={('owner','secretary-school'):{'wecom':self.source}},
            source_grants={('owner','secretary-school'):{'wecom':{'read','receive','disconnect'}}},
            notification={'spool_dir':r/'spool','hermes_get':lambda _: {},
                'channels':{('owner','secretary-school'):{'fixture':{'label':'fixture','to':'chat:test','binding_target':'bot'}}}},
            schedule={'server':self.server,'notification_identity_for':lambda binding,row:self.identity,
                'can_read':lambda identity,eid:identity['principal']=='owner' and identity['profile']=='secretary-school',
                'channel_for':lambda binding,payload:'fixture','quiet_for':lambda selector:None},clock=self.now)
        self.server.start()
        self.assertEqual(self.server._schedule_interval,1.0)
        self.holder=CoreSession(r/'host.sock').connect()
        challenge=self.holder.material_authority('challenge',{});p={'challenge':challenge,'materials':[material()],'actions':['read']}
        signed=TurnSigner(self.key,owner='owner',chat='chat').issue(event(),'material_issue',p)
        self.native=self.holder.material_authority('issue',{'payload':p,'credential':signed})
        self.authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,()),store.notification_fence)
        self.bindings.register(self.native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=self.authority)
    def tearDown(self):
        if getattr(self,'holder',None):self.holder.close();self.holder=None
        if getattr(self,'server',None):self.server.stop();self.server=None
    def queue(self,eid,advance,selector=None):
        return CoreClient(self.root/'host.sock').call('ui26_schedule_reminders',{'selector':selector or self.native['selector'],'operation':'queue','args':{'event_id':eid,'version':1,'advance_seconds':advance,'channel':'chat:test'}})
    def wait_rows(self,count,timeout=10):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            with self.server.store._lock:rows=self.server.store.conn.execute('SELECT * FROM ui26_notifications ORDER BY rowid').fetchall()
            if len(rows)>=count and all(row['phase']=='published' and (self.root/'spool/new'/(row['outbox_id']+'.json')).is_file() for row in rows):return rows
            time.sleep(.05)
        self.fail(f'expected {count} reservations, observed {len(rows)}')
    def consume(self,sender):
        with patch.dict(os.environ,{'ASSISTHUB_CORE_HOST_SOCKET':str(self.root/'host.sock'),'ASSISTHUB_DB_PATH':str(self.root/'db')}):
            asyncio.run(OutboxConsumer(self.root/'spool',lambda:sender).process_once())
    def test_configured_startup_normal_tick_and_restart(self):
        now=self.now();start=now+timedelta(minutes=4);end=start+timedelta(hours=1);title='长😀'*2500
        ev=self.server.store.command('record_event',{'title':title,'starts_at':start.isoformat(),'ends_at':end.isoformat()},now)['event'];eid=ev['event_id']
        a=self.queue(eid,3600);b=self.queue(eid,1800);self.assertNotEqual(a['key'],b['key'])
        rows=self.wait_rows(2);self.assertEqual(len(rows),2)
        keys={a['key'],b['key']};self.assertEqual({r['dedupe_key'] for r in rows},keys)
        self.assertEqual(self.server.store.conn.execute('SELECT title FROM events WHERE event_id=?',(eid,)).fetchone()[0],title)
        mids=[r['outbox_id'] for r in rows]
        for row in rows:
            msg=json.loads((self.root/'spool/new'/(row['outbox_id']+'.json')).read_text());validate_message(msg)
            self.assertIn(row['dedupe_key'],msg['body']['content']);self.assertLessEqual(len(msg['body']['content']),4000)
            self.assertEqual(msg['body']['content'],sch._outgoing_body(title,sch._instant(start.isoformat()),row['dedupe_key'],'chat:test'))
            bound=self.server.store.conn.execute('SELECT job_id,reminder_key FROM schedule_native_admissions WHERE reminder_key=?',(row['dedupe_key'],)).fetchone()
            self.assertEqual(bound['reminder_key'],row['dedupe_key'])
            self.assertEqual(self.server.store.conn.execute('SELECT dedupe_key FROM jobs WHERE id=?',(bound['job_id'],)).fetchone()['dedupe_key'],row['dedupe_key'])
        grants=tuple(Grant('customer','owner','owner','notification',mid,'notification.send',self.now()+timedelta(hours=1),False) for mid in mids)
        self.authority.replace(AuthoritySnapshot('owner',True,grants));sender=Sender();self.consume(sender);self.assertEqual(len(sender.calls),2)
        self.holder.close();self.holder=None;old_tick=self.server._schedule_thread
        self.server.stop();self.assertFalse(old_tick.is_alive());self.server=None
        self._start();self.consume(sender);self.assertEqual(len(sender.calls),2)
        with self.server.store._lock: self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],2)
        with self.assertRaises(CoreError) as rejected:self.queue(eid,3600)
        self.assertEqual(rejected.exception.code,'SERVICE_REJECTED')
        with self.server.store._lock:self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],2)
    def test_wrong_profile_no_admission_and_expired_claim(self):
        now=self.now();start=now+timedelta(minutes=4)
        ev=self.server.store.command('record_event',{'title':'fixture','starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat()},now)['event'];eid=ev['event_id']
        with self.assertRaises(CoreError) as public:
            CoreClient(self.root/'core.sock').call('ui26_schedule_reminders',{'selector':self.native['selector'],'operation':'queue','args':{'event_id':eid,'version':1,'advance_seconds':3600,'channel':'chat:test'}})
        self.assertEqual(public.exception.code,'SERVICE_REJECTED')
        self.identity=dict(IDENTITY,profile='wrong')
        with self.assertRaises(CoreError) as rejected:self.queue(eid,3600)
        self.assertEqual(rejected.exception.code,'SERVICE_REJECTED')
        self.identity=dict(IDENTITY)
        with self.server.store._lock:self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM schedule_native_admissions').fetchone()[0],0)
        with self.server.store.notification_fence.hold():
            with self.server.store._lock:
                raw=sch.queue_reminder(self.server.store.conn,eid,1,1800,'chat:test',now);self.server.store.conn.commit()
            self.server._schedule_wakeup.set()
        end=time.monotonic()+5
        while time.monotonic()<end:
            with self.server.store._lock:row=self.server.store.conn.execute('SELECT state FROM jobs WHERE dedupe_key=?',(raw['key'],)).fetchone()
            if row['state']=='uncertain':break
            time.sleep(.05)
        self.assertEqual(row['state'],'uncertain')
        with self.server.store._lock:self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
        sender=Sender();self.consume(sender);self.assertEqual(sender.calls,[])
        with self.server.store.notification_fence.hold():
            admitted=self.server.schedule_admission.queue(self.native['selector'],eid,1,3600,'chat:test',self.now())
            job=jobs.lease(self.server.store,sch.JOB_KIND,1);self.assertEqual(job['id'],admitted['job_id'])
            self.server.schedule_admission.clock=lambda:datetime.now(timezone.utc)+timedelta(seconds=3)
            with self.assertRaises(jobs.StaleAttemptError):self.server.schedule_admission.begin_effect(job['id'],job['attempt_id'])
        with self.server.store._lock:self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM ui26_notifications').fetchone()[0],0)
    def test_unknown_fake_ack_is_not_resent_after_gateway_reconstruction(self):
        now=self.now();start=now+timedelta(minutes=4)
        ev=self.server.store.command('record_event',{'title':'fixture','starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat()},now)['event']
        self.queue(ev['event_id'],3600);row=self.wait_rows(1)[0];mid=row['outbox_id']
        grant=Grant('customer','owner','owner','notification',mid,'notification.send',self.now()+timedelta(hours=1),False)
        self.authority.replace(AuthoritySnapshot('owner',True,(grant,)))
        sender=Sender(ambiguous=True);self.consume(sender);self.assertEqual(len(sender.calls),1)
        self.assertEqual(json.loads((self.root/'spool/failed'/(mid+'.receipt.json')).read_text())['status'],'delivery_unknown')
        self.consume(sender);self.assertEqual(len(sender.calls),1)
    def test_stop_waits_for_inflight_dispatch(self):
        now=self.now();start=now+timedelta(minutes=4)
        ev=self.server.store.command('record_event',{'title':'fixture','starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat()},now)['event']
        entered=threading.Event();release=threading.Event();done=threading.Event();errors=[]
        original=self.server.schedule_notifications.dispatch
        def paused(*args,**kwargs):
            entered.set()
            if not release.wait(8):raise RuntimeError('fixture barrier timeout')
            return original(*args,**kwargs)
        def stop():
            try:self.server.stop()
            except Exception as exc:errors.append(repr(exc))
            finally:done.set()
        try:
            with patch.object(self.server.schedule_notifications,'dispatch',paused):
                self.queue(ev['event_id'],3600);self.assertTrue(entered.wait(5))
                thread=threading.Thread(target=stop);thread.start()
                # Longer than the tick client's two-second socket timeout:
                # the server handler, not only the client thread, must drain.
                self.assertFalse(done.wait(2.5),'stop closed Store while tick dispatch was active')
                release.set();thread.join(8);self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
            self.holder.close();self.holder=None;self.server=None
        finally:release.set()

    def test_awc4_schedule_worker_and_jobs_lease_share_single_injected_clock(self):
        from assisthub_core.schedule_worker import ScheduleWorker
        now = self.now()
        future_due = now + timedelta(hours=2)
        with self.server.store._lock:
            job_id = jobs.enqueue(self.server.store, sch.JOB_KIND, {'event_id': 'e-clock'}, dedupe_key='k-clock-1', run_after=future_due)
        # Wall clock is 2h before future_due: default jobs.lease returns None.
        with self.server.store.notification_fence.hold():
            self.assertIsNone(jobs.lease(self.server.store, sch.JOB_KIND, 60, now=now))
        # Advancing ScheduleWorker's single injected clock past future_due leases the job deterministically.
        virtual_now = [future_due + timedelta(minutes=1)]
        seen_admit = []
        class _ClockAdmission:
            store = self.server.store
            host = self.server.schedule_notifications
            def admit(self, jid, aid):
                seen_admit.append((jid, aid))
                return {'job_id': jid, 'attempt_id': aid, 'disposition': 'verified_new', 'selector': self.native_sel}
            def begin_effect(self, jid, aid):
                pass
            def finish(self, jid, aid, status):
                pass
        adm = _ClockAdmission()
        adm.native_sel = self.native['selector']
        worker = ScheduleWorker(self.server.store, self.server.schedule_notifications, adm, lambda sel: None, clock=lambda: virtual_now[0])
        with patch.object(self.server.schedule_notifications, 'dispatch', return_value={'status': 'stale'}):
            res = worker.step()
        self.assertEqual(res['status'], 'done')
        self.assertEqual(res['job_id'], job_id)
        self.assertEqual(len(seen_admit), 1)
        self.assertEqual(seen_admit[0][0], job_id)

if __name__=='__main__':unittest.main(verbosity=2)
