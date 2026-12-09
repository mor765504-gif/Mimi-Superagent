"""Actual current I0 U07 + own Core/consumer; synthetic analysis/effect ports.

No native/model invocation. U08 a4 retains native empty-tool/session evidence.
I0 source is read-only, supplied by the bounded a5 runner's PYTHONPATH.
"""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(BACKEND / 'core'), str(BACKEND / 'deploy/mimi-bili'),
                str(BACKEND / 'deploy/hermes')]
# This owner checkout intentionally lacks U07; use the supplied current shared
# implementation read-only, including when discovered by the old local runner.
sys.path.append(str(BACKEND.parents[2] / 'I0/.local/backend'))
from adapters import ui26_connections as u07
from assisthub_core.store import Store
from assisthub_core.preferences import PreferencesService, PreferenceError
from bili_api import BiliAPI
import bili_job
from ui26_preferences import U07BiliGrant
from ui26_rating import canonical, RatingInput
from ui26_scoring import MimiBiliScoring

VIDEO = dict(content_id='bilibili:BV1c3na6mE2c', bvid='BV1c3na6mE2c', aid=123, mid=456)
SOURCE = dict(source_event_id='synthetic-a5-source', video=VIDEO,
              content=[dict(ref='video:0', text='Synthetic distributed systems evidence')],
              author_evidence=[dict(ref='author:0', text='Synthetic independent author evidence')])


class SyntheticAnalysisPort:
    session_id = 'synthetic-a5-analysis'
    last_receipt = None

    def __init__(self): self.calls = 0

    def analyze(self, source):
        self.calls += 1
        result = dict(schema='mimi.bili.rating.v1', source=source.binding,
            video=dict(score=8, reason='Synthetic video fixture',
                       evidence=[dict(ref='video:0', quote='distributed systems')]),
            author=dict(score=4, reason='Synthetic separate author fixture',
                        evidence=[dict(ref='author:0', quote='independent author evidence')]))
        raw = canonical(result)
        self.last_receipt = dict(object='hermes.agent.rating.analysis', completed=True,
            tools=[], session_id=self.session_id, final_response=raw,
            fixture='synthetic-analysis-port-not-native-evidence')
        return raw


class ScoringPermissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u08-a5-')
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        # Disposable original Store only; no migration or shared source edits.
        for sql in (BACKEND / 'core/assisthub_core/ui26_schema_preferences.sql',
                    Path(u07.__file__).parents[1] / 'core/assisthub_core/ui26_schema_connections.sql'):
            self.store.conn.executescript(sql.read_text())
        self.profile = dict(timezone='UTC')
        self.identity = dict(authenticated=True, principal='synthetic-a5-owner',
                             profile_id='synthetic-a5-profile', profile=self.profile,
                             allowed_sessions=[SyntheticAnalysisPort.session_id])
        self.u07_identity = {**self.identity, 'profile': self.identity['profile_id']}
        self.scope = (self.identity['principal'], self.identity['profile_id'])
        self.prefs = PreferencesService(self.store,
            clock=lambda: datetime(2026, 10, 26, 4, tzinfo=timezone.utc))
        self.wire, self.nav_calls = [], []
        self.on_resolve = None
        self.post_unknown = False
        self.mismatch = False
        def protocol(request, timeout):
            self.wire.append(request)
            if request.method == 'GET':
                if self.on_resolve: self.on_resolve()
                result = dict(code=0, data=dict(bvid=VIDEO['bvid'], aid=999 if self.mismatch else VIDEO['aid'],
                                               owner=dict(mid=VIDEO['mid'])))
            else:
                if self.post_unknown: raise TimeoutError('synthetic uncertainty AFTER POST entry')
                result = dict(code=0, data=None)
            return io.BytesIO(json.dumps(result).encode())
        self.api = BiliAPI(cookie='SYNTHETIC', csrf='SYNTHETIC', opener=protocol)
        def nav(method, url, headers):
            self.nav_calls.append((method, url))
            return 200, dict(code=0, data=dict(isLogin=True, mid=17))
        self.nav = nav
        self.grants = {self.scope: {'bilibili': {'read'}}}
        self.sources = {self.scope: {'bilibili': self.source()}}
        self.connections = u07.ConnectionService(self.store, self.sources, self.grants)
        self.store.conn.execute('INSERT INTO ui26_source_bindings VALUES(?,?,?,?,?,?)',
                                (*self.scope, 'bilibili', '17', 1, 1))
        self.grant = U07BiliGrant(self.connections, lambda: self.u07_identity, account_mid=17)
        self.analysis = SyntheticAnalysisPort()

    def tearDown(self):
        self.store.close(); self.tmp.cleanup()

    def source(self, writes=False):
        class ExistingLifecyclePort:
            def enabled(inner): return True
        return u07.BilibiliSource(lambda: 'SYNTHETIC', 17, lifecycle=ExistingLifecyclePort(),
            http=self.nav, installed_operations={'collect': self.api.collect, 'follow': self.api.follow} if writes else None)

    def authorize_writes(self):
        self.sources[self.scope]['bilibili'] = self.source(writes=True)
        self.grants[self.scope]['bilibili'] = {'read', 'collect', 'follow'}

    def save(self, value=True):
        p = self.identity['principal']
        v = self.prefs.get(p, self.profile)['version']
        return self.prefs.save(p, self.profile, {'auto_collect_follow_enabled': value},
                               expected_version=v, request_key='save-' + str(v))

    def scorer(self, **kwargs):
        return MimiBiliScoring(self.prefs, self.api, self.analysis,
            identity_provider=lambda: self.identity, interests_provider=lambda _: ['distributed systems'],
            authorized=self.grant, **{'threshold': 7, 'author_threshold': 3, 'folder_id': 99, **kwargs})

    def effects(self):
        return [dict(consumer=r[0], status=r[1], receipt=json.loads(r[2]) if r[2] else None)
                for r in self.store.conn.execute('SELECT consumer,status,receipt_json FROM ui26_preference_effects')]

    def test_actual_readonly_u07_completed_job_report_and_cache_both_policies(self):
        for name, thresholds in [('none', dict(threshold=None, author_threshold=None)), ('configured', {})]:
            with self.subTest(policy=name):
                # This is the exact actual service failure reported by I0.
                for permission in ('collect', 'follow'):
                    with self.assertRaises(u07.ConnectionError) as raised:
                        self.connections.read_binding(self.u07_identity, 'bilibili', permission=permission)
                    self.assertEqual((raised.exception.status, raised.exception.code), (403, 'source_permission_denied'))
                scorer = self.scorer(**thresholds)
                source = {**deepcopy(SOURCE), 'source_event_id': SOURCE['source_event_id'] + '-' + name}
                state = self.root / name; state.mkdir()
                digest = state / 'digest.md'
                digest.write_text('## Synthetic\n- 作者：Fixture\n- 链接：https://www.bilibili.com/video/' + VIDEO['bvid'] + '/\n')
                round_path = state / 'bili_round.py'; round_path.write_text('raise AssertionError("fixture runner only")')
                results = []
                before = self.analysis.calls
                for replay in (False, True):
                    self.save(not replay)
                    version = self.prefs.get(self.identity['principal'], self.profile)['version']
                    stdout = io.StringIO()
                    with patch.multiple(bili_job, STATE=state, CURSOR=state / 'cursor.json', REPORT=state / 'report.md'), \
                            patch.object(bili_job, 'load_keywords', return_value=['synthetic']), redirect_stdout(stdout):
                        code = bili_job.main(preferences=self.prefs, identity_provider=lambda: self.identity,
                            authorized=self.grant, round_path=round_path,
                            runner=lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=f'digest={digest}', stderr=''),
                            scoring=scorer, captured_sources=lambda _: [deepcopy(source)])
                    self.assertEqual(code, 0)
                    self.assertIn('report appended:', stdout.getvalue())
                    result = json.loads(next(line.split('=', 1)[1] for line in stdout.getvalue().splitlines()
                                             if line.startswith('ui26_rating=')))
                    results.append(result)
                    self.assertEqual(result['analysis_status'], 'succeeded')
                    self.assertEqual(result['reason'], 'cached' if replay else 'analyzed')
                    for effect in result['effects'].values():
                        self.assertEqual(effect, dict(allowed=False, reason='source_permission_denied', version=version))
                    self.assertEqual(self.analysis.calls, before + 1)
                    self.assertEqual(self.wire, [])
                self.assertEqual(results[0]['native'], results[1]['native'])
                self.assertEqual(results[0]['rating'], results[1]['rating'])
                self.assertEqual((state / 'job-runs.txt').read_text(), '2')
                self.assertEqual((state / 'report.md').read_text().count('刷完一轮'), 2)
                bound = RatingInput.bind(source, self.identity, ['distributed systems'])
                row = self.store.conn.execute("SELECT status,receipt_json FROM ui26_preference_effects WHERE consumer='mimi_rating' AND request_key=?", (bound.key,)).fetchone()
                self.assertEqual(row[0], 'succeeded')
                self.assertEqual(json.loads(row[1]), dict(rating=results[0]['rating'], native=results[0]['native']))
                print('READONLY_JOB_EVIDENCE=' + canonical(dict(policy=name,
                    first=results[0], replay=results[1], persisted_status=row[0],
                    analysis_port_calls=self.analysis.calls - before, bili_api_requests=len(self.wire),
                    reports=2, analysis_boundary='synthetic port; a4 native proof retained')))
        self.assertEqual([e['consumer'] for e in self.effects()], ['mimi_rating', 'mimi_rating'])
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM ui26_preference_effects WHERE consumer='proactive'").fetchone()[0], 0)

    def test_actual_authorized_positive_then_unknown_post_replay_no_resend(self):
        self.authorize_writes()
        scorer = self.scorer()
        first = scorer.consume(SOURCE)
        self.assertEqual([e['status'] for e in first['effects'].values()], ['succeeded', 'succeeded'])
        self.assertEqual([r.method for r in self.wire], ['GET', 'POST', 'POST'])
        count = len(self.wire)
        self.assertEqual(scorer.consume(SOURCE)['reason'], 'cached')
        self.assertEqual(len(self.wire), count)
        uncertain = {**deepcopy(SOURCE), 'source_event_id': 'synthetic-unknown-post'}
        self.post_unknown = True
        with self.assertRaises(TimeoutError): scorer.consume(uncertain)
        self.assertEqual(self.wire[-1].method, 'POST')
        self.assertEqual(self.effects()[-1]['status'], 'unknown')
        # Core reopen and same source/key; never resend the uncertain collect.
        self.store.close(); self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.prefs.store = self.connections.store = self.store
        self.post_unknown = False
        count, analyses = len(self.wire), self.analysis.calls
        replay = scorer.consume(uncertain)
        self.assertEqual(replay['effects']['collect']['status'], 'unknown')
        # Follow was not attempted; its original semantics still permit its first write.
        self.assertEqual([r.method for r in self.wire[count:]], ['GET', 'POST'])
        count = len(self.wire)
        self.assertEqual(scorer.consume(uncertain)['effects']['collect']['status'], 'unknown')
        self.assertEqual((len(self.wire), self.analysis.calls), (count, analyses))

    def test_actual_revocation_at_both_reserved_rechecks_no_write(self):
        for phase in ('after-reserve', 'after-identity'):
            with self.subTest(phase=phase):
                self.authorize_writes(); self.save(True)
                def revoke():
                    self.grants[self.scope]['bilibili'] = {'read'}
                    self.save(False)
                begin = self.prefs.begin_effect
                def reserve(*args, **kwargs):
                    result = begin(*args, **kwargs)
                    if args[2] == 'bili_collect' and result['allowed'] and phase == 'after-reserve': revoke()
                    return result
                self.on_resolve = revoke if phase == 'after-identity' else None
                source = {**deepcopy(SOURCE), 'source_event_id': 'synthetic-' + phase}
                count = len(self.wire)
                with patch.object(self.prefs, 'begin_effect', side_effect=reserve):
                    result = self.scorer().consume(source)
                effect = result['effects']['collect']
                self.assertFalse(effect['allowed'])
                self.assertEqual(effect['reason'], 'source_permission_denied')
                self.assertEqual(effect['status'], 'failed')
                self.assertEqual(effect['source_receipt'], {'code': 'source_permission_denied'})
                self.assertEqual(effect['version'], self.prefs.get(self.identity['principal'], self.profile)['version'])
                self.assertLess(effect['effect_version'], effect['version'])
                self.assertEqual([r.method for r in self.wire[count:]], [] if phase == 'after-reserve' else ['GET'])
                self.assertTrue(all(not e['allowed'] for e in result['effects'].values()))
                self.assertEqual(self.effects()[-1]['status'], 'failed')

    def test_other_u07_core_and_identity_errors_keep_real_meaning(self):
        scorer = self.scorer()
        for exc in (u07.ConnectionError('source_permission_denied', 503),
                    u07.ConnectionError('session_permission_denied', 403), RuntimeError('synthetic unexpected error')):
            with self.subTest(error=str(exc)), patch.object(self.connections, 'read_binding', side_effect=exc):
                with self.assertRaises(type(exc)) as raised: scorer.consume(SOURCE)
                self.assertIs(raised.exception, exc)
        self.authorize_writes()
        # A genuine Core get failure must not be converted into permission denial.
        exc = PreferenceError('SYNTHETIC_CORE_FAILURE', 'synthetic', 503)
        with patch.object(self.prefs, 'get', side_effect=exc), self.assertRaises(PreferenceError):
            scorer.consumer.rated(self.identity['principal'], self.profile, VIDEO, 8, 'core-failure', author_score=4)
        # Actual U07 trusted identity error propagates, even at the reserved recheck.
        begin = self.prefs.begin_effect
        def change_identity(*args, **kwargs):
            result = begin(*args, **kwargs)
            if args[2] == 'bili_collect' and result['allowed']: self.u07_identity['profile'] = None
            return result
        with patch.object(self.prefs, 'begin_effect', side_effect=change_identity):
            with self.assertRaises(u07.ConnectionError) as raised: scorer.consume(SOURCE)
        self.assertEqual(raised.exception.code, 'trusted_identity_missing')
        self.assertEqual(self.effects()[-1]['status'], 'unknown')
        self.assertEqual(self.wire, [])

    def test_native_identity_mismatch_and_post_lookup_core_failure_no_write(self):
        self.authorize_writes(); self.mismatch = True
        result = self.scorer().consume(SOURCE)
        self.assertEqual(result['effects']['collect']['source_receipt']['code'], 'NATIVE_IDENTITY_MISMATCH')
        self.assertEqual([r.method for r in self.wire], ['GET', 'GET'])
        self.mismatch = False
        exc = PreferenceError('SYNTHETIC_CORE_FAILURE', 'synthetic', 503)
        real_get = self.prefs.get
        def core_get(*args):
            if broken[0]: raise exc
            return real_get(*args)
        broken = [False]
        self.on_resolve = lambda: broken.__setitem__(0, True)
        source = {**deepcopy(SOURCE), 'source_event_id': 'synthetic-core-after-lookup'}
        with patch.object(self.prefs, 'get', side_effect=core_get):
            with self.assertRaises(PreferenceError) as raised: self.scorer().consume(source)
        self.assertIs(raised.exception, exc)
        self.assertEqual(self.effects()[-1]['status'], 'unknown')
        self.assertFalse(any(r.method == 'POST' for r in self.wire))


if __name__ == '__main__': unittest.main()
