"""Bounded real cron/Core/U08/U22 composition, only local no_agent scripts.

Run in a scrubbed process with UI26_NATIVE_ROOT naming the marked source copy.
No scheduler process, external job, account write, model or channel is started.
"""
from pathlib import Path
import hashlib
import json
import os
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[3]
BACKEND=Path(os.environ.get('UI26_BACKEND', ROOT.parent/'backend')).resolve()
sys.path[:0]=[str(ROOT),str(BACKEND),str(BACKEND/'core'),str(BACKEND/'deploy/hermes')]


class NativeProducers(unittest.TestCase):
    def test_patch_orders_and_idempotence(self):
        from deploy.hermes import ui26_message_identity as identity,patch_hermes_approval as approval,patch_hermes_memory_prompt as memory
        from deploy.mimi_cli.ui26_host import prepare_native_sources
        native=Path(os.environ['UI26_NATIVE_ROOT']).resolve()
        original=Path(os.environ['UI26_NATIVE_ORIGINAL']).resolve()
        paths=('gateway/platforms/api_server.py','agent/turn_finalizer.py','agent/turn_context.py')
        source={p:(original/p).read_text() for p in paths}
        first=identity.patched_sources(source)
        first[paths[0]]=approval.patch_native_session_source(first[paths[0]])
        second=dict(source);second[paths[0]]=approval.patch_native_session_source(second[paths[0]])
        second=identity.patched_sources(second)
        self.assertEqual(first,second)
        self.assertEqual(memory.patched_source(identity.patched_sources(source)[paths[2]]),identity.patched_sources({**source,paths[2]:memory.patched_source(source[paths[2]])})[paths[2]])
        files=prepare_native_sources(native);before={p:hashlib.sha256((native/p).read_bytes()).hexdigest() for p in files}
        self.assertEqual(files,prepare_native_sources(native));self.assertEqual(before,{p:hashlib.sha256((native/p).read_bytes()).hexdigest() for p in files})

    def test_real_native_job_result_policy_skip_and_separate_producer(self):
        from deploy.mimi_cli import ui26_host as root
        from deploy.hermes import ui26_routines_hook as hooks
        with tempfile.TemporaryDirectory(prefix='u26-producers-',dir='/tmp') as directory:
            state=Path(directory).resolve();home=state/'hermes';home.mkdir();(home/'scripts').mkdir()
            prior=os.environ.get('HERMES_HOME');os.environ['HERMES_HOME']=str(home)
            sys.path.insert(0,str(Path(os.environ['UI26_NATIVE_ROOT']).resolve()))
            from cron import jobs,executions,scheduler
            from assisthub_core.store import Store
            from assisthub_core.service_host import CoreServiceHost
            from assisthub_core.preferences import PreferencesClient
            from deploy.hermes.ui26_routines import HermesJobs
            from server.shared.ui26_host import create_application,PrivilegedClient
            auth=dict(authenticated=True,principal='isolated-owner',profile='isolated-profile',allowed_sessions=['s'],allowed_seats=['seat'])
            identities={'browser':auth};count=home/'count'
            (home/'scripts/success.py').write_text("from pathlib import Path\np=Path("+repr(str(count))+")\np.write_text((p.read_text() if p.exists() else '')+'run\\n')\nprint('actual isolated native proposal')\n")
            job=jobs.create_job(prompt='Local native proactive proposal',schedule='every 1h',name='Isolated routine',deliver='local',repeat=None,script='success.py',no_agent=True)
            jid=job['id']
            def request(path,method='GET',body=None):
                if path.endswith('/pause'):jobs.pause_job(jid)
                elif path.endswith('/resume'):jobs.resume_job(jid)
                return {'job':jobs.get_job(jid)}
            store=Store(state/'core.db',state/'blobs');host=CoreServiceHost(store,scopes={})
            provider=HermesJobs(request,hooks.NativeResults(home/'cron/output'))
            try:
                app=create_application(host,root=ROOT,identity_for=identities.get,verify_session=lambda request:'browser',native_for=lambda identity:None,selectors={('isolated-owner','isolated-profile'):'browser'},
                    preference_profiles={'browser':dict(principal=auth['principal'],profile={'timezone':'UTC'})},
                    routine_providers={'hermes':provider},routine_bindings=[dict(provider='hermes',job_id=jid,principals=[auth['principal']],profile=auth['profile'],session_id='s',seat_id='seat',timezone='UTC',history_complete=False)],routine_producer_selectors={'producer':'browser'})
                hook=root.native_routine_hook(app.services,producer_selector='producer',home=home,job_ids=[jid]);hooks.configure(hook)
                port=PrivilegedClient(host);prefs=PreferencesClient(port,{auth['principal']:'browser'})
                version=prefs.get(auth['principal'],auth['profile'])['version']
                prefs.save(auth['principal'],auth['profile'],{'proactive_suggestions_enabled':True},expected_version=version,request_key='enable-proactive')
                root.configure_proactive_jobs(prefs,identities={jid:lambda:identities.get('browser')},target_sessions={jid:'s'})
                def execute():
                    execution=executions.create_execution(jid,source='isolated-native-test');current=jobs.get_job(jid);current['execution_id']=execution['id']
                    self.assertIsNotNone(executions.mark_execution_running(execution['id']))
                    os.environ['_HERMES_CRON_EXTERNAL_WORKER']=execution['id']
                    try:self.assertTrue(scheduler.run_one_job(current))
                    finally:os.environ.pop('_HERMES_CRON_EXTERNAL_WORKER',None)
                    return executions.get_execution(execution['id']),current
                row,original_job=execute();self.assertEqual(row['status'],'completed',row);self.assertEqual(count.read_text(),'run\n')
                scheduler.tick(verbose=False,can_dispatch=lambda:False)
                view=app.services['routines_guard'].call('get',dict(provider='hermes',job_id=jid),auth)
                self.assertEqual(view['run_count'],1);self.assertTrue(view['last_result_ref'])
                result=app.services['routines_guard'].call('result',dict(provider='hermes',job_id=jid,run_id=row['id']),auth)
                self.assertIn('actual isolated native proposal',json.dumps(result))
                replay=root.run_proactive_native_job(original_job,scheduler=scheduler)
                self.assertIsNone(replay['native_result']);self.assertEqual(count.read_text(),'run\n')
                version=prefs.get(auth['principal'],auth['profile'])['version']
                prefs.save(auth['principal'],auth['profile'],{'proactive_suggestions_enabled':False},expected_version=version,request_key='disable-proactive')
                skipped,_=execute();self.assertEqual(skipped['status'],'failed',skipped);self.assertIn('ui26_policy_skip:',skipped['error']);self.assertEqual(skipped['delivery_outcome'],'suppressed_policy');self.assertEqual(count.read_text(),'run\n')
                self.assertEqual(jobs.get_job(jid)['last_status'],'policy_skipped')
                scheduler.tick(verbose=False,can_dispatch=lambda:False)
                view=app.services['routines_guard'].call('get',dict(provider='hermes',job_id=jid),auth);self.assertEqual(view['run_count'],2)
                denied=port.call('ui26_routines',dict(selector='browser',operation='native_evidence',args=dict(provider='hermes',job_id=jid,run_id=row['id'])))
                self.assertEqual(denied['routine_error']['code'],'PRODUCER_REQUIRED')
                self.assertEqual(app.services['routines_guard'].usage(auth)['items'],[])
                identities.clear()
                with self.assertRaises(PermissionError):hook.tick()
                print(json.dumps(dict(native_job_id=jid,native_run_id=row['id'],policy_skip_id=skipped['id'],count=view['run_count'],core_attempts_invented=0)))
            finally:
                hooks._HOOK=None;root._PROACTIVE=None;jobs.remove_job(jid);host.material_authority.close();store.close()
                if prior is None:os.environ.pop('HERMES_HOME',None)
                else:os.environ['HERMES_HOME']=prior


if __name__=='__main__':unittest.main(verbosity=2)
