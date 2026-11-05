"""Controlled native Hermes cron + real Core; no external service calls."""
import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest


class ReconciliationThreadTests(unittest.IsolatedAsyncioTestCase):
    async def test_reconcile_preserves_context_and_does_not_block_loop(self):
        import contextvars
        import threading
        from deploy.mimi_cli.mimi_routine_features import _reconcile
        marker = contextvars.ContextVar('test_profile')
        marker.set('default')
        started, release = threading.Event(), threading.Event()
        def sync_work():
            started.set()
            if not release.wait(5): raise RuntimeError('test worker timed out')
            return marker.get()
        task = asyncio.create_task(_reconcile(sync_work))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            await asyncio.wait_for(asyncio.sleep(.01), 1)
            self.assertFalse(task.done())
        finally:
            release.set()
        self.assertEqual(await task, 'default')


class RevokedLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_revoked_session_drains_without_minting_authority(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import patch
        from assisthub_core.ui26_routines import RoutineError
        from deploy.mimi_cli.mimi_routine_features import RoutineFeatures
        from deploy.hermes import ui26_routines_hook as hooks
        from gateway import run
        from cron import scheduler
        with tempfile.TemporaryDirectory() as directory:
            feature=RoutineFeatures(home=directory,request=lambda *a,**k:None,
                bindings=[dict(provider='hermes',job_id='job',principals=['owner'],profile='default',session_id='revoked')],producer_selector='producer')
            pending=['durable-terminal']
            class Hook:
                job_ids={'job'}
                def tick(self): raise RoutineError('ROUTINE_FORBIDDEN','revoked',403)
            hook=Hook(); stop=threading.Event(); worker=SimpleNamespace(is_alive=lambda:False)
            feature._hook=hook; feature._lifecycle=(stop,object(),worker,worker)
            feature._services={'ui26.routine_identity':lambda _:dict(authenticated=True,principal='owner',profile='default',allowed_sessions=[]),
                'routines_guard':SimpleNamespace(bindings={('hermes','job'):feature.bindings[0]})}
            with patch.object(hooks,'_HOOK',hook), patch.object(run,'_stop_cron_provider'), patch.object(scheduler,'get_running_job_ids',return_value=[]):
                result=await feature.close()
                self.assertIsNone(hooks._HOOK)
            self.assertTrue(stop.is_set());self.assertEqual(result,{'state':'closed_with_deferred_reconciliation','deferred_job_ids':['job']})
            self.assertEqual(pending,['durable-terminal'])
            self.assertIsNone(feature._lifecycle)

    async def test_unrelated_forbidden_is_not_suppressed(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import patch
        from assisthub_core.ui26_routines import RoutineError
        from deploy.mimi_cli.mimi_routine_features import RoutineFeatures
        from deploy.hermes import ui26_routines_hook as hooks
        from gateway import run
        from cron import scheduler
        with tempfile.TemporaryDirectory() as directory:
            feature=RoutineFeatures(home=directory,request=lambda *a,**k:None,
                bindings=[dict(provider='hermes',job_id='job',principals=['owner'],profile='default',session_id='live')],producer_selector='producer')
            class Hook:
                job_ids={'job'}
                def tick(self): raise RoutineError('ROUTINE_FORBIDDEN','unexplained',403)
            hook=Hook();worker=SimpleNamespace(is_alive=lambda:False)
            feature._hook=hook;feature._lifecycle=(threading.Event(),object(),worker,worker)
            feature._services={'ui26.routine_identity':lambda _:dict(authenticated=True,principal='owner',profile='default',allowed_sessions=['live']),
                'routines_guard':SimpleNamespace(bindings={('hermes','job'):feature.bindings[0]})}
            with patch.object(hooks,'_HOOK',hook), patch.object(run,'_stop_cron_provider'), patch.object(scheduler,'get_running_job_ids',return_value=[]):
                with self.assertRaises(RoutineError): await feature.close()
                self.assertIs(hooks._HOOK,hook)


class NativeRoutineLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_native_job_and_core(self):
        from cron import jobs
        from gateway.config import GatewayConfig
        from gateway.run import GatewayRunner
        from assisthub_core.store import Store
        from assisthub_core.service_host import CoreServiceHost
        from server.shared.ui26_host import create_application
        from deploy.mimi_cli.mimi_routine_features import RoutineFeatures
        from deploy.hermes import ui26_routines_hook
        root = Path(os.environ['ROUTINE_TEST_STATE'])
        home = root/'home'; home.mkdir(exist_ok=True); (home/'scripts').mkdir(exist_ok=True)
        (home/'scripts/job.py').write_text("from pathlib import Path\nimport time\nPath(" + repr(str(root/'started')) + ").write_text('started')\ntime.sleep(2)\nprint('controlled native cron result')\n")
        now = datetime.now(timezone.utc)
        job = jobs.create_job(prompt='Controlled cron', schedule=(now+timedelta(seconds=2)).isoformat(),
            deliver='local', script='job.py', no_agent=True)
        jid = job['id']
        active = [True]
        auth = {'authenticated':True,'principal':'owner','profile':'default','allowed_seats':['mimi'],'allowed_sessions':[]}
        def identity(selector): return dict(auth) if active[0] and selector == 'live-owner' else None
        def request(path, method='GET', body=None):
            if path.endswith('/pause'): jobs.pause_job(jid)
            elif path.endswith('/resume'): jobs.resume_job(jid)
            if path.startswith('/api/jobs?'): return {'jobs':jobs.list_jobs(include_disabled=True)}
            return {'job':jobs.get_job(jid)}
        binding = dict(provider='hermes',job_id=jid,principals=['owner'],profile='default',timezone='UTC',history_complete=False)
        features = RoutineFeatures(home=home, request=request, bindings=[binding], producer_selector='producer')
        store = Store(root/'core.db',root/'blobs');host = CoreServiceHost(store,scopes={})
        port=object()
        profile=dict(bindings={'mimi':'default'},config_revision='1',native_port=port,clients={'default':object()})
        app = create_application(host,root=Path(__file__).resolve().parents[4]/'frontend',
            identity_for=identity,verify_session=lambda _: 'live-owner',native_for=lambda _:None,
            selectors={('owner','default'):'live-owner'},profile_config={'scopes':{('owner','default'):profile}},**features.options)
        from assisthub_core.ui26_profiles import NativeReadback
        from hermes_state import SessionDB
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        from deploy.mimi_cli.mimi_inbox_features import mount_c1
        from server.app import create_server
        import threading, json
        from urllib.request import urlopen
        route_service=app.services['mimi_profiles'].services[('owner','default')]
        reserved=route_service.reserve('mimi','cron-route');attempt=route_service.mark_native_attempt(port,reserved['route_id'],reserved['revision'])
        route=route_service.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
        sid=route['native_sid'];auth['allowed_sessions']=[sid]
        app.services['routines_guard'].bindings[('hermes',jid)].update(session_id=sid,seat_id='mimi',name='Native cron')
        app.services['ui26.task_core'].stores[('owner','default')]=store
        native=SessionDB(root/'inbox-native.db');native.create_session(sid,'api_server',user_id='owner',profile_name='default')
        owner=C1NativeSessionOwnership(app.services['mimi_profiles'],native,'owner','default')
        cleanup=mount_c1(app,ownership=owner,selector='live-owner')
        http=create_server(app,port=0);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        runner = GatewayRunner(GatewayConfig()); runner._primary_profile_name = 'default'
        svc = app.services['routines_guard']
        payload = dict(provider='hermes',job_id=jid,expected_version=0,request_key='pause',enabled=False)
        paused = svc.call('set_enabled',payload,auth); self.assertFalse(paused['enabled'])
        payload.update(expected_version=1,request_key='resume',enabled=True)
        resumed = svc.call('set_enabled',payload,auth); self.assertTrue(resumed['enabled'])
        guard = svc.call('set_guard',dict(provider='hermes',job_id=jid,expected_version=2,request_key='guard',mode='snooze'),auth)
        self.assertEqual(guard['guard']['mode'],'snooze')
        await asyncio.sleep(3)
        try:
            await features.start(runner,app.services)
            for _ in range(150):
                if (root/'started').exists(): break
                await asyncio.sleep(.1)
            self.assertTrue((root/'started').exists())
            active[0] = False
            with self.assertRaises(PermissionError): features._hook.tick()
            denied = host.call('ui26_routines',dict(selector='producer',operation='list',args={}),privileged=True)
            self.assertEqual(denied['routine_error']['code'], 'ROUTINE_FORBIDDEN')
            active[0] = True
            closing = asyncio.create_task(features.close())
            await asyncio.sleep(.2)
            self.assertFalse(closing.done(), 'accepted job must finish before shutdown')
            await closing
            for _ in range(300):
                await asyncio.sleep(.1)
                view = app.services['routines_guard'].call('get',dict(provider='hermes',job_id=jid),auth)
                if view['observed_run_count']: break
            self.assertEqual(view['observed_run_count'],1,view)
            self.assertIsNone(view['run_count'])
            self.assertEqual(view['coverage'], 'lower_bound')
            self.assertTrue(view['last_result_ref'])
            result = app.services['routines_guard'].call('result',dict(provider='hermes',job_id=jid,run_id=view['runs'][0]['run_id']),auth)
            self.assertIn('controlled native cron result',result['result']['text'])
            with urlopen('http://127.0.0.1:%s/api/features/notifications/items'%http.server_port,timeout=5) as response:
                inbox=json.load(response)
            native_items=[item for item in inbox['items'] if item['title']=='Native cron']
            self.assertEqual(len(native_items),1,inbox)
            self.assertIn('controlled native cron result',native_items[0]['content'])
            self.assertFalse(native_items[0]['delivered'])
            self.assertEqual(svc.call('quota_access',{},auth), {'authorized': True})
            self.assertEqual(svc.usage(auth)['items'], [])
            persisted = svc.call('get',dict(provider='hermes',job_id=jid),auth)
            self.assertEqual(persisted['guard']['mode'], 'snooze')
            self.assertFalse(ui26_routines_hook._HOOK)
        finally:
            active[0] = True
            await features.close()
            if runner._session_db is not None: await runner._session_db.close()
            http.shutdown();http.server_close();thread.join();cleanup();native.close()
            host.material_authority.close();store.close()
        reopened = Store(root/'core.db',root/'blobs'); host2 = CoreServiceHost(reopened,scopes={})
        try:
            app2 = create_application(host2,root=Path(__file__).resolve().parents[4]/'frontend',
                identity_for=identity,verify_session=lambda _: 'live-owner',native_for=lambda _:None,
                selectors={('owner','default'):'live-owner'},**features.options)
            reloaded = app2.services['routines_guard'].call('get',dict(provider='hermes',job_id=jid),auth)
            self.assertEqual(reloaded['observed_run_count'],1)
            self.assertEqual(reloaded['guard']['mode'],'snooze')
            self.assertTrue(reloaded['last_result_ref'])
        finally:
            host2.material_authority.close();reopened.close()
