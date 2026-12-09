"""C0-only bounded synthetic actual-Mimi probe, always fake Bili effects.

Use the final I0 integrated Core (its Store registers the preferences migration).
Host factory returns ONLY HermesRatingAnalysis, using the selected runtime and a
host-admitted synthetic analysis session. This script never loads Bili cookies.
Output is private local evidence; do not commit real native session/raw output.
"""
import argparse
import importlib
import io
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit


def probe(analysis, preferences, *, event_id):
    from bili_api import BiliAPI
    from ui26_scoring import MimiBiliScoring
    from ui26_rating import HermesRatingAnalysis
    if not isinstance(analysis, HermesRatingAnalysis):
        raise TypeError('Factory must return the actual HermesRatingAnalysis adapter')
    identity = {'authenticated': True, 'principal': 'u08-c0-synthetic-probe',
                'profile_id': 'u08-c0-synthetic-profile', 'profile': {'timezone': 'UTC'},
                'allowed_sessions': [analysis.session_id]}
    video = {'content_id': 'bilibili:BV1c3na6mE2c', 'bvid': 'BV1c3na6mE2c', 'aid': 123, 'mid': 456}
    source = {'source_event_id': event_id, 'video': video,
              'content': [{'ref': 'synthetic:transcript:0', 'text':
                  'Synthetic test video: replication improves availability in distributed systems. '
                  'Network partitions create tradeoffs between consistency and availability.'}],
              'author_evidence': []}
    captured = []
    def fake_bili(request, timeout):
        captured.append({'method': request.method, 'path': urlsplit(request.full_url).path})
        data = {'bvid': video['bvid'], 'aid': video['aid'], 'owner': {'mid': video['mid']}} if request.method == 'GET' else None
        return io.BytesIO(json.dumps({'code': 0, 'data': data}).encode())
    api = BiliAPI(cookie='synthetic-probe-only', csrf='synthetic-probe-only', opener=fake_bili)
    scorer = MimiBiliScoring(preferences, api, analysis, identity_provider=lambda: identity,
        interests_provider=lambda _: ['distributed systems and evidence-grounded explanations'],
        authorized=lambda principal, operation: principal == identity['principal'],
        # Synthetic gate values ONLY. No user/production threshold is configured.
        threshold=0, author_threshold=0, folder_id=99)
    first = scorer.consume(source)
    replay = scorer.consume(source)
    if first.get('analysis_status') != 'succeeded' or replay.get('reason') != 'cached':
        raise AssertionError('Native completion/cached replay not established')
    if replay['rating']['author']['score'] is not None:
        raise AssertionError('No author evidence must remain unknown')
    if first['native'] != replay['native'] or len([r for r in captured if r['method'] == 'POST']) > 1:
        raise AssertionError('Replay changed native receipt or duplicated fake effects')
    return {'evidence_level': 'C0 actual selected Mimi runtime, synthetic content, always fake Bili transport',
            'first': first, 'replay': replay, 'fake_bili_requests': captured}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend-root', type=Path, required=True)
    parser.add_argument('--native-root', type=Path, required=True)
    parser.add_argument('--host-factory', required=True, help='trusted installed module:function -> HermesRatingAnalysis')
    parser.add_argument('--artifact-dir', type=Path, required=True,
                        help='new private directory; reuse it on replay, never rekey an uncertain attempt')
    args = parser.parse_args()
    if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
        raise SystemExit('STOP_REQUESTED')
    sys.path[:0] = [str(args.backend_root / 'core'), str(args.backend_root / 'deploy/mimi-bili'),
                   str(args.backend_root / 'deploy/hermes'), str(args.native_root)]
    from assisthub_core.store import Store
    from assisthub_core.preferences import PreferencesService
    args.artifact_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with Store(args.artifact_dir / 'synthetic-core.db', args.artifact_dir / 'blobs') as store:
        if not store.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui26_preference_effects'").fetchone():
            raise SystemExit('Use final I0 integrated Store migration; this probe applies no manual DDL')
        module, symbol = args.host_factory.split(':', 1)
        analysis = getattr(importlib.import_module(module), symbol)()
        result = probe(analysis, PreferencesService(store), event_id='u08-c0-actual-mimi-synthetic-1')
        (args.artifact_dir / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'result': 'PASS', 'evidence': str(args.artifact_dir / 'result.json'),
                      'real_bili_actions': 0, 'publication': 'private C0 artifact, not Git'}))


if __name__ == '__main__': main()
