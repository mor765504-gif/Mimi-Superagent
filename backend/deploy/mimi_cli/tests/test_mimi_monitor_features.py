"""Monitor composition with real App, Core, native Store and existing adapters."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_routines import RoutineService
from deploy.mimi_cli.mimi_monitor_features import MonitorConfig, bind
from deploy.mimi_cli.mimi_workshop import NativeWorkshop
from deploy.mimi_cli.mimi_workshop_delivery import NativeDelivery
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime
from server.app import App, Request
from server.features.routines_guard.feature import register as routine_routes
from server.features.workshop_deliver.feature import register as delivery_routes
from server.shared.profiles_host import ProfilesHost
from server.shared.transport import ApiError
from server.shared.workshop_control import WorkshopError


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); root = Path(self.tmp.name)
        self.core = CoreStore(root/'core.db', root/'blobs')
        self.conn = sqlite3.connect(root/'native.db', check_same_thread=False)
        migrate(self.conn); self.conn.commit(); self.native = Store(self.conn)
        epoch = self.native.acquire_writer('monitor-test')
        runtime = Runtime(self.native, object(), writer_epoch=epoch,
            resolve_binding=lambda _: {'resource_capacities':{'cpu':4}})
        ctx = dict(principal_ref='p',scope_ref='s',origin_event_id='o',writer_epoch=epoch)
        node = dict(node_key='n',goal='monitor only',context_refs=[],
            result_rule={'kind':'native_check','name':'check'},execution_profile_ref='inherit',
            environment_ref='work',resource_claims={'cpu':2})
        self.assertEqual(runtime.submit_plan(ctx,'plan',1,[node],[])['outcome'],'ACCEPTED')
        # Native scheduler reserves the real attempt; no executor is launched.
        with self.native.atomic(epoch):
            runtime._advance()
        self.auth = {'authenticated':True,'principal':'owner','profile':'default'}
        self.active = True
        self.scope = ('owner','default')
        other_scope = ('other','default')
        self.profiles = ProfilesHost(SimpleNamespace(store=self.core), selectors={self.scope:'x',other_scope:'other'},
            identity_for=lambda _: self.auth if self.active else None,
            scopes={s:dict(bindings={'mimi':'default'}, config_revision='1',
                native_port=object(), clients={'default':object()}) for s in (self.scope,other_scope)})
        binding = dict(provider='hermes',job_id='job',principals=['owner'],profile='default',
                       timezone='UTC', history_complete=False)
        self.routine = RoutineService(self.core, {}, [binding])
        self.routine.bindings[('hermes','other-job')] = {**binding,'job_id':'other-job','principals':['other']}
        producer = {**self.auth, 'routine_producer':True}
        self.routine.native('native_evidence', {'provider':'hermes','job_id':'job','run_id':'run1',
            'usage': {'fire_id':'fire1','ts':'2026-11-06T00:00:00Z','model':'test',
                'prompt_tokens':3,'completion_tokens':5,'total_tokens':8,'error':None}}, producer)
        self.app = App(services={'routines_guard':self.routine})
        self.app.set_auth_provider(lambda _:self.auth)
        routine_routes(self.app); delivery_routes(self.app)
        self.gateway = SimpleNamespace(runtime=runtime,
            policy=SimpleNamespace(config={'resource_capacities':{'cpu':4}}))
        self.github, self.close = bind(self.app, profiles=self.profiles, native_gateway=self.gateway,
            config=MonitorConfig(self.scope,'mor765504-gif/Mimi-Superagent',12))
        # Real routing and delivery adapter; controlled accepted candidate isolates
        # monitor testing from acceptance execution and all delivery effects.
        workshop = NativeWorkshop.__new__(NativeWorkshop)
        workshop.profiles=self.profiles; workshop.scope=self.scope; workshop.repo_id='local'
        workshop.journal_path=root/'delivery.db'
        delivery = NativeDelivery(workshop, github=self.github)
        delivery._candidate = lambda payload, identity: (
            {'task_id':payload['task_id'], 'attempt_id':'a', 'combined_sha':'fixture', 'evidence':[]},
            {'result_ref':'result', 'result_id':'r', 'verification':'verified'}, 'sid')
        workshop.delivery=delivery
        self.app.services.update(workshop_control=workshop,workshop_deliver_repo_id='local')

    def tearDown(self):
        self.close(); self.conn.close(); self.core.close(); self.tmp.cleanup()

    def api(self, method, path, body=None, query=None):
        return self.app.handle(Request(method,path,query or {},{},body))

    def test_app_core_quota_usage_refresh_and_revocation(self):
        status = self.api('GET','/api/features/routines_guard/quota')[1]
        self.assertIsNone(status['sources']['quotas']['items'][0]['remaining_pct'])
        execution = status['sources']['execution']
        self.assertEqual(execution['counts']['held_claims'], {'cpu':2})
        self.assertEqual(execution['counts']['configured_resource_capacities'], {'cpu':4})
        self.assertEqual(execution['counter_scope'], 'host_wide_all_scopes')
        usage = self.api('GET','/api/features/routines_guard/usage')[1]
        self.assertEqual(usage['native_items'][0]['total_tokens'],8)
        self.assertIsNone(usage['native_items'][0]['cost'])
        self.assertEqual(usage['native_coverage'],'lower_bound')
        self.gateway.policy.config['resource_capacities']={'cpu':6}
        self.assertEqual(self.api('GET','/api/features/routines_guard/quota')[1]['sources']['execution']['counts']['configured_resource_capacities'],{'cpu':6})
        self.active=False
        with self.assertRaises(ApiError): self.api('GET','/api/features/routines_guard/quota')
        with self.assertRaises(ApiError): self.api('GET','/api/features/routines_guard/usage')
        code,_ = self.api('POST','/api/features/workshop_deliver/github/refresh',{'task_id':'x'})
        self.assertEqual(code,401)

    def test_scope_and_transport_are_not_browser_selectable(self):
        with self.assertRaises(ApiError): self.app.transport.request('monitor','/api/status',method='POST')
        with self.assertRaises(ApiError): self.app.transport.request('monitor','/api/status?repo=other')
        code,value=self.api('GET','/api/features/workshop_deliver/github',query={'task_id':['x'],'repo':['attacker/repo']})
        self.assertEqual(code,200); self.assertEqual(value['status'],'unknown')
        self.assertEqual(self.github.request.__self__.config.repo,'mor765504-gif/Mimi-Superagent')
        self.auth={'authenticated':True,'principal':'other','profile':'default'}
        with self.assertRaises(ApiError): self.api('GET','/api/features/routines_guard/quota')
        with self.assertRaises(ApiError): self.api('GET','/api/features/routines_guard/usage')
        self.assertEqual(self.api('GET','/api/features/workshop_deliver/github',query={'task_id':['x']})[0],403)
        with self.assertRaises(WorkshopError): self.github('status', self.auth)

    def test_explicit_host_config_and_unknown_capacity(self):
        value={'version':1,'scope':['owner','default'],'repo':'mor765504-gif/Mimi-Superagent','pull':12}
        self.assertEqual(MonitorConfig.from_mapping(value).scope,self.scope)
        for change in ({'pull':True}, {'scope':[]}, {'repo':'example.org/a/b'}, {'extra':'x'}, {'version':True}):
            with self.assertRaises(ValueError): MonitorConfig.from_mapping({**value,**change})
        self.gateway.policy.config.pop('resource_capacities')
        data=self.api('GET','/api/features/routines_guard/quota')[1]
        self.assertIsNone(data['sources']['execution']['counts']['configured_resource_capacities'])

    def test_refresh_failure_clears_previous_observation(self):
        pull=self.github.request.__self__
        pull.value={'status':'observed','head_sha':'a'*40}
        with patch('deploy.mimi_cli.mimi_monitor_features.subprocess.run',side_effect=OSError('unavailable')):
            code,value=self.api('POST','/api/features/workshop_deliver/github/refresh',{'task_id':'x'})
        self.assertEqual(code,200); self.assertEqual(value['status'],'unavailable')
        self.assertNotIn('head_sha',value)

    @unittest.skipUnless(os.environ.get('MIMI_MONITOR_LIVE_GH') == '1','explicit read-only live PR test')
    def test_live_gh_through_app_existing_delivery_adapter(self):
        code,first=self.api('GET','/api/features/workshop_deliver/github',query={'task_id':['x']})
        self.assertEqual(code,200); self.assertEqual(first['status'],'unknown')
        code,observed=self.api('POST','/api/features/workshop_deliver/github/refresh',{'task_id':'x','repo':'attacker/repo'})
        self.assertEqual(code,200); self.assertEqual(observed['status'],'observed',observed)
        self.assertEqual(observed['repository'].lower(),'mor765504-gif/mimi-superagent')
        self.assertEqual(observed['number'],12); self.assertRegex(observed['head_sha'],r'^[0-9a-f]{40}$')
        self.assertEqual(self.api('GET','/api/features/workshop_deliver/github',query={'task_id':['x']})[1],observed)
        print('LIVE_GH_OBSERVATION',observed)


if __name__ == '__main__': unittest.main()
