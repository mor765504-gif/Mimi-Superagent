"""Isolated legacy main proof; all browsing/comment effects captured, never sent."""
from contextlib import nullcontext, redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import types
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(BACKEND / 'core'), str(BACKEND / 'deploy/mimi-bili')]
from assisthub_core.store import Store
from assisthub_core.preferences import PreferencesService
import bili_job as job
import bili_api


def prove():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        state, data = root / 'state', root / 'data'
        state.mkdir(); data.mkdir()
        store = Store(root / 'core.db', root / 'blobs')
        store.conn.executescript((BACKEND / 'core/assisthub_core/ui26_schema_preferences.sql').read_text())
        now = [datetime(2026, 10, 26, 4, tzinfo=timezone.utc)]
        prefs = PreferencesService(store, clock=lambda: now[0])
        profile = {'timezone': 'Asia/Shanghai'}
        who = [{'authenticated': True, 'principal': 'alice', 'profile': profile}]
        grant = [True]
        round_path = root / 'bili_round.py'
        round_path.write_text('raise AssertionError("Captured boundary must never execute this file")')
        interests = root / 'interests.yaml'
        interests.write_text('core: [a, b, c, d, e, f]\n')
        digest = data / 'digest.md'
        digest.write_text('## First\n- 作者：Author 1\n- 链接：https://www.bilibili.com/video/BV1c3na6mE2c/\n字幕段：1\n\nObserved first words\n## Second\n- 作者：Author 2\n- 链接：https://www.bilibili.com/video/BV1Q541167Qg/\n字幕段：1\n\nObserved second words')
        rounds, comments, generated = [], [], []
        def run(argv, **kwargs):
            rounds.append({'argv': argv, 'timeout': kwargs['timeout']})
            return types.SimpleNamespace(returncode=0, stdout='digest=' + str(digest), stderr='')
        def post(c, bv, text, ats, **kwargs):
            comments.append({'bvid': bv, 'text': text, 'ats': ats, **kwargs})
            return 777
        def generate(title, author, quote, target=None):
            generated.append({'title': title, 'author': author, 'quote': quote, 'target': target})
            return 'Generated only by captured fixture'
        gen = types.SimpleNamespace(generate=generate, persona_revision=lambda: 'fixture-persona')
        config = {'STATE': state, 'REPORT': data / 'reports.md', 'CURSOR': state / 'keyword-cursor.json',
                  'COMMENT_LOG': state / 'comments.jsonl', 'INTERESTS': interests, 'VENV': sys.executable}
        output = io.StringIO()
        def call(**overrides):
            return job.main(**{'preferences': prefs, 'identity_provider': lambda: who[0],
                              'authorized': lambda principal, operation: grant[0] and principal == 'alice' and operation == 'browse',
                              'round_path': str(round_path), **overrides})
        with patch.multiple(job, **config), patch.object(job.subprocess, 'run', side_effect=run), \
                patch.object(bili_api, 'client', side_effect=lambda bv: nullcontext(object())), \
                patch.object(bili_api, 'post', side_effect=post), \
                patch.object(bili_api, 'top_comments', return_value=[{'mid': '88', 'text': 'A useful comment to answer', 'like': 4, 'uname': 'Commenter', 'rpid': 99, 'root': 99}]), \
                patch.dict(sys.modules, {'comment_gen': gen}), redirect_stdout(output):
            prefs.save('alice', profile, {'off_peak_browsing_enabled': False}, expected_version=0, request_key='off')
            assert call() == 0 and not rounds and not job.CURSOR.exists() and not job.REPORT.exists()
            prefs.save('alice', profile, {'off_peak_browsing_enabled': True}, expected_version=1, request_key='on')
            assert call() == 0
            assert json.loads(rounds[0]['argv'][2]) == ['a','b','c','d']
            cursor = job.CURSOR.read_text()
            assert len(comments) == 1 and comments[0]['bvid'] == 'BV1c3na6mE2c'
            # Disable through the actual persisted Store, reopen consumer/Store.
            prefs.save('alice', profile, {'off_peak_browsing_enabled': False}, expected_version=2, request_key='off2')
            store.close(); store = Store(root / 'core.db', root / 'blobs')
            prefs = PreferencesService(store, clock=lambda: now[0])
            assert call() == 0 and len(rounds) == 1 and job.CURSOR.read_text() == cursor
            prefs.save('alice', profile, {'off_peak_browsing_enabled': True}, expected_version=3, request_key='on2')
            grant[0] = False
            assert call() == 0 and len(rounds) == 1 and job.CURSOR.read_text() == cursor
            grant[0] = True
            prefs.save('bob', profile, {'off_peak_browsing_enabled': False}, expected_version=0, request_key='bob-off')
            who[0] = {'authenticated': True, 'principal': 'bob', 'profile': profile}
            assert call() == 0 and len(rounds) == 1 and job.CURSOR.read_text() == cursor
            who[0]['principal'] = 'alice'
            now[0] = datetime(2026, 10, 26, 2, tzinfo=timezone.utc)
            assert call() == 0 and len(rounds) == 1 and job.CURSOR.read_text() == cursor
            now[0] = datetime(2026, 10, 26, 4, tzinfo=timezone.utc)
            try:
                call(round_path='relative/bili_round.py')
                raise AssertionError('Missing installed path was accepted')
            except ValueError:
                pass
            assert job.CURSOR.read_text() == cursor
            for _ in range(3):
                assert call() == 0
            assert [json.loads(r['argv'][2]) for r in rounds] == [
                ['a','b','c','d'], ['e','f','a','b'], ['c','d','e','f'], ['a','b','c','d']]
            assert len(comments) == 2 and comments[1]['bvid'] == 'BV1Q541167Qg'
            assert comments[1]['parent'] == 99 and comments[1]['root'] == 99
            assert 'Observed first words' in generated[0]['quote'] and 'Observed second words' in generated[1]['quote']
            assert (state / 'job-runs.txt').read_text() == '4'
            assert len(job.COMMENT_LOG.read_text().splitlines()) == 2
            report = job.REPORT.read_text()
            assert report.count('刷完一轮') == 4 and 'rpid 777' in report
            who[0]['authenticated'] = False
            try:
                call()
                raise AssertionError('Unauthenticated invocation accepted')
            except PermissionError:
                pass
        decisions = [json.loads(line.split('=',1)[1]) for line in output.getvalue().splitlines() if line.startswith('ui26_browse=')]
        assert decisions[0] == {'principal': 'alice', 'allowed': False, 'reason': 'disabled', 'version': 1}
        assert decisions[1]['version'] == 2 and decisions[2]['version'] == 3
        assert any(d['principal'] == 'bob' and d['version'] == 1 and not d['allowed'] for d in decisions)
        assert any(d['reason'] == 'outside_window' and d['version'] == 4 for d in decisions)
        store.close()
        print(json.dumps({'evidence_level': 'isolated_actual_legacy_main_with_captured_external_effects',
                          'decisions': decisions, 'rounds': rounds, 'comments': comments}, ensure_ascii=False))


if __name__ == '__main__':
    prove()
