"""Focused real producer paths, temporary Core; external effects stay captured."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest

BACKEND = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(BACKEND / 'core'), str(BACKEND / 'deploy/mimi-bili'), str(BACKEND / 'deploy/hermes')]
from assisthub_core.store import Store
from assisthub_core.preferences import PreferencesService
from bili_job import rated_video
from ui26_preferences import RatingPolicy, SourceRating, U07BiliGrant
from ui26_proactive_hook import ProactiveJobHook, NativeSuggestion
import bili_api


class ProducerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.store.conn.executescript((BACKEND / 'core/assisthub_core/ui26_schema_preferences.sql').read_text())
        self.profile = {'timezone': 'Asia/Shanghai'}
        self.prefs = PreferencesService(self.store, clock=lambda: datetime(2026,10,26,4,tzinfo=timezone.utc))
        self.identity = {'authenticated': True, 'principal': 'alice', 'profile': self.profile, 'allowed_sessions': ['session']}
        self.video = {'content_id':'bilibili:BV1c3na6mE2c', 'bvid':'BV1c3na6mE2c', 'aid':123, 'mid':456}
        self.effects = []
        self.api = types.SimpleNamespace(resolve_video=lambda bvid: dict(self.video),
            collect=lambda aid, folder: self.effects.append(('collect',aid,folder)) or {'code':0},
            follow=lambda mid: self.effects.append(('follow',mid)) or {'code':0})

    def tearDown(self):
        self.store.close(); self.tmp.cleanup()

    def save(self, **changes):
        v = self.prefs.get('alice', self.profile)['version']
        self.prefs.save('alice', self.profile, changes, expected_version=v, request_key='save'+str(v))

    def rate(self, **changes):
        return rated_video(**{'preferences': self.prefs, 'api':self.api, 'principal':'alice',
            'profile':self.profile, 'video':self.video, 'score':90, 'author_score':0.8,
            'rating_id':'source-event-1', 'threshold':80, 'author_threshold':0.7,
            'folder_id':99, 'authorized':lambda *_:True, **changes})

    def test_exact_u07_read_binding_adapter_scope_and_read_only_capability(self):
        calls = []
        identity = {'authenticated':True,'principal':'alice','profile':'host-profile-scope'}
        class Connections:
            def read_binding(self, actual, source, *, permission):
                calls.append((actual,source,permission))
                if permission != 'read':
                    raise PermissionError('Observed source exposes read only')
                return types.SimpleNamespace(account_id='456'), {'full_ready':True,'target':'456','permissions':['read']}
        grant = U07BiliGrant(Connections(), lambda:identity, account_mid=456)
        self.assertTrue(grant('alice','browse'))
        self.assertEqual(calls[0],(identity,'bilibili','read'))
        with self.assertRaises(PermissionError): grant('alice','collect')
        with self.assertRaises(PermissionError): grant('alice','follow')
        count = len(calls)
        self.assertFalse(grant('bob','browse'))
        self.assertEqual(len(calls),count)

    def test_actual_legacy_main_in_isolated_process(self):
        result = subprocess.run([sys.executable, str(Path(__file__).with_name('producer_process.py'))], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads(result.stdout)
        self.assertEqual(len(evidence['rounds']),4)
        self.assertEqual(len(evidence['comments']),2)
        print('ISOLATED_MAIN_EVIDENCE='+result.stdout.strip())

    def test_pending_policy_separate_author_scores_and_native_identity(self):
        pending = self.rate(threshold=None, author_threshold=None)
        self.assertEqual({r['reason'] for r in pending.values()}, {'rating_policy_pending'})
        self.assertEqual(self.effects, [])
        self.assertEqual(self.rate(author_score=None)['follow']['reason'], 'rating_source_pending')
        self.assertEqual(self.effects, [('collect',123,99)])
        self.assertEqual(self.rate(author_score=0.6, rating_id='author-low')['follow']['reason'], 'below_threshold')
        for bad in [True, float('nan'), float('inf'), 'up']:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError): SourceRating('e',bad)
                with self.assertRaises(ValueError): RatingPolicy(bad,None)
        for bad in ['BVfake', 'BV0000000000', 'BV1c3na6mE2c/']:
            with self.assertRaises(ValueError): self.rate(video={**self.video, 'bvid':bad})
        for bad in [True, 0, -1, 123.0, '00123', '١٢٣', '+123']:
            for field in ['aid','mid']:
                with self.assertRaises(ValueError): self.rate(video={**self.video, field:bad})
        for field in ['aid','mid']:
            count = len(self.effects)
            actual = {**self.video,field:999}
            self.api.resolve_video = lambda bvid, actual=actual: actual
            result = self.rate(rating_id='mismatch-'+field)
            self.assertEqual(result['collect']['source_receipt']['code'],'NATIVE_IDENTITY_MISMATCH')
            self.assertEqual(result['follow']['status'],'failed')
            self.assertEqual(len(self.effects),count)

    def test_permission_and_preference_rechecked_after_identity_read(self):
        allowed = [True]
        def resolve(bvid):
            allowed[0] = False
            return dict(self.video)
        self.api.resolve_video = resolve
        result = self.rate(authorized=lambda *_:allowed[0])
        self.assertEqual(result['collect']['source_receipt']['code'],'SOURCE_GRANT_REVOKED')
        self.assertEqual(result['follow']['reason'],'source_not_authorized')
        self.assertEqual(self.effects,[])
        def disable(bvid):
            self.save(auto_collect_follow_enabled=False)
            return dict(self.video)
        self.api.resolve_video = disable
        result = self.rate(rating_id='disabled-during-read')
        self.assertEqual(result['collect']['source_receipt']['code'],'PREFERENCE_REVOKED')
        self.assertEqual(result['follow']['reason'],'disabled')
        self.assertEqual(self.effects,[])

    def test_hook_uses_native_callback_once_with_restart_daily_quota(self):
        hook = ProactiveJobHook(self.prefs, {'job':lambda:dict(self.identity)})
        def execute():
            self.effects.append('native-producer')
            return NativeSuggestion('rotated-session','Real boundary fixture content',{'result_ref':'native-output','run_id':'r1'})
        def run(run_id):
            return hook.run(job_id='job',run_id=run_id,session_id='session',prompt='native job prompt',execute=execute)
        self.assertEqual(run('r1')['reason'],'disabled')
        self.save(proactive_suggestions_enabled=True)
        self.assertEqual(run('r1')['hermes_receipt']['session_id'],'rotated-session')
        self.store.close(); self.store = Store(self.root/'core.db',self.root/'blobs')
        self.prefs = PreferencesService(self.store,clock=lambda:datetime(2026,10,26,4,tzinfo=timezone.utc))
        hook = ProactiveJobHook(self.prefs, {'job':lambda:dict(self.identity)})
        self.assertEqual(run('r1')['reason'],'duplicate')
        self.assertEqual(run('r2')['status'],'succeeded')
        self.save(proactive_suggestions_enabled=False)
        self.assertEqual(run('r3')['reason'],'disabled')
        self.save(proactive_suggestions_enabled=True)
        self.assertEqual(run('r3')['reason'],'daily_limit')
        self.assertEqual(self.effects,['native-producer','native-producer'])
        with self.assertRaises(PermissionError):
            hook.run(job_id='unbound',run_id='r4',session_id='session',prompt='x',execute=execute)
        self.identity['allowed_sessions'] = []
        with self.assertRaises(PermissionError): run('r4')

    def test_hook_rechecks_scope_and_keeps_unknown_without_duplicate(self):
        self.save(proactive_suggestions_enabled=True)
        reads = []
        def current():
            reads.append(1)
            return {**self.identity,'allowed_sessions':['session'] if len(reads)==1 else []}
        hook = ProactiveJobHook(self.prefs, {'job':current})
        args = dict(job_id='job',run_id='r',session_id='session',prompt='native prompt',
                    execute=lambda:self.effects.append('must not execute'))
        with self.assertRaises(PermissionError): hook.run(**args)
        self.assertEqual(self.effects,[])
        hook = ProactiveJobHook(self.prefs, {'job':lambda:self.identity})
        self.assertEqual(hook.run(**args)['status'],'unknown')
        args['run_id'] = 'bad-result'
        with self.assertRaises(ValueError): hook.run(**{**args,'execute':lambda:NativeSuggestion('s',' ',{})})
        self.assertEqual(hook.run(**{**args,'run_id':'third'})['reason'],'daily_limit')

    def test_concrete_native_job_adapter_preserves_tuple_and_execution_options(self):
        self.save(proactive_suggestions_enabled=True)
        hook = ProactiveJobHook(self.prefs, {'job':lambda:self.identity})
        job = {'id':'job','execution_id':'exec-1','prompt':'actual native job prompt','model':'native-config','skills':['native-skill']}
        original = (True, '# Native output', 'A generated suggestion', None)
        seen = []
        def run_job(actual_job, **options):
            seen.append((actual_job,options))
            return original
        scheduler = types.SimpleNamespace(run_job=run_job, _is_cron_silence_response=lambda text:text=='NO_REPLY')
        teardown = []
        result = hook.run_native_job(job,scheduler=scheduler,target_session_id='session',defer_agent_teardown=teardown)
        self.assertIs(result['native_result'],original)
        self.assertEqual(seen,[(job,{'execution_id':'exec-1','defer_agent_teardown':teardown})])
        self.assertEqual(result['decision']['hermes_receipt']['object'],'hermes.cron.suggestion')
        self.assertNotIn('session_id',result['decision']['hermes_receipt'])
        duplicate = hook.run_native_job(job,scheduler=scheduler,target_session_id='session')
        self.assertEqual(duplicate['decision']['reason'],'duplicate')
        self.assertIsNone(duplicate['native_result'])
        self.assertEqual(len(seen),1)
        self.save(proactive_suggestions_enabled=False)
        skipped = hook.run_native_job({**job,'execution_id':'exec-2'},scheduler=scheduler,target_session_id='session')
        self.assertEqual(skipped['decision']['reason'],'disabled')
        self.assertIsNone(skipped['native_result'])
        self.assertEqual(len(seen),1)
        self.save(proactive_suggestions_enabled=True)
        scheduler.run_job = lambda *a,**k:(False,'# Native failure','','provider refused')
        failed = hook.run_native_job({**job,'execution_id':'exec-2'},scheduler=scheduler,target_session_id='session')
        self.assertEqual(failed['native_result'],(False,'# Native failure','','provider refused'))
        self.assertEqual(failed['decision']['status'],'unknown')
        self.assertEqual(hook.run_native_job({**job,'execution_id':'exec-3'},scheduler=scheduler,target_session_id='session')['decision']['reason'],'daily_limit')

    def test_preserved_legacy_comment_protocol(self):
        calls = []
        class Client:
            cookies = types.SimpleNamespace(jar=[types.SimpleNamespace(name='bili_jct',value='fixture-only')])
            def get(self,url,params):
                calls.append(('GET',url,params))
                data = {'aid':123} if url.endswith('/view') else {'replies':[{'rpid':7,'member':{'mid':8,'uname':'u'},'content':{'message':' words '},'like':9}]}
                return types.SimpleNamespace(status_code=200,json=lambda:{'code':0,'data':data})
            def post(self,url,data):
                calls.append(('POST',url,data))
                return types.SimpleNamespace(status_code=200,json=lambda:{'code':0,'data':{'rpid_str':'17'}})
        client = Client()
        self.assertEqual(bili_api.aid_of(client,self.video['bvid']),123)
        self.assertEqual(bili_api.top_comments(client,self.video['bvid'])[0]['text'],'words')
        self.assertEqual(bili_api.post(client,self.video['bvid'],'hello',[(8,'u')],parent=7,root=7),17)
        self.assertEqual(calls[-1][2]['parent'],7)
        self.assertEqual(json.loads(calls[-1][2]['at_name']),[{'mid':8,'name':'u'}])


if __name__ == '__main__': unittest.main()
