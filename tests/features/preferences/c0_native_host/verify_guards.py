"""Supplement the full probe with explicit local rejected/unknown no-retry cases.

Run in a clean child via the recipe in README. Never executes a live provider.
No captured prompt, provider exception text, response, receipt or DB is exported.
"""
from __future__ import annotations
import argparse
from contextlib import redirect_stdout, redirect_stderr
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import threading
import traceback

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend-root', type=Path, required=True)
    parser.add_argument('--native-root', type=Path, required=True)
    parser.add_argument('--private-source', type=Path, required=True)
    parser.add_argument('--case', required=True)
    args = parser.parse_args()
    if not args.case.replace('-', '').isalnum():
        raise ValueError('explicit_case_required')
    from host_factory import factory, STOP
    if STOP.exists():
        return 75
    root = HERE / '.private' / args.case
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    # This entry point rejects ambient environments; launcher must prepare them.
    if Path(os.environ['HOME']) != root / 'home' or Path(os.environ['HERMES_HOME']) != root / 'hermes':
        raise ValueError('isolated_launcher_required')
    (root / 'home').mkdir(mode=0o700)
    (root / 'hermes').mkdir(mode=0o700)
    backend, native = args.backend_root.resolve(), args.native_root.resolve()
    sys.path[:0] = [str(backend), str(backend/'core'), str(backend/'deploy/hermes'),
                   str(backend/'deploy/mimi-bili'), str(native), str(backend/'tests/ui26/scoring_host')]

    def audit(event, values):
        if event == 'socket.connect' and isinstance(values[1], tuple) and values[1][0] not in ('127.0.0.1', '::1'):
            raise PermissionError('loopback_only')
        if event == 'socket.getaddrinfo' and values[0] not in ('127.0.0.1', '::1', 'localhost', None):
            raise PermissionError('loopback_dns_only')
    sys.addaudithook(audit)
    requests, wire = [], []
    mode = 'rejected-json'

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_GET(self):
            self.send_response(200); self.end_headers()
            self.wfile.write(b'{"data":[{"id":"synthetic-c0-guards","context_length":131072}]}')
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append(mode)
            assert not request.get('tools') and request.get('max_tokens') == 2048
            if mode == 'unknown-503':
                self.send_response(503); self.end_headers()
                self.wfile.write(b'{"error":{"message":"synthetic_unknown_transport"}}')
                return
            raw = next(m['content'] for m in reversed(request['messages']) if m['role'] == 'user')
            data = json.loads(raw[raw.index('{'):])
            def grade(records):
                return dict(score=8 if records else None, reason='Synthetic rejection case',
                            evidence=[dict(ref=records[0]['ref'], quote=records[0]['text'][:40])] if records else [])
            # Valid native completion, strict rating parser must reject extra action.
            content = json.dumps(dict(schema='mimi.bili.rating.v1', source=data['source'],
                video=grade(data['content_data']), author=grade(data['author_data']), follow=True))
            reply = dict(id='synthetic-guard', object='chat.completion', created=0, model=request['model'],
                choices=[dict(index=0, message=dict(role='assistant', content=content), finish_reason='stop')],
                usage=dict(prompt_tokens=10, completion_tokens=10, total_tokens=20))
            self.send_response(200)
            if request.get('stream'):
                self.send_header('Content-Type', 'text/event-stream'); self.end_headers()
                reply['object'] = 'chat.completion.chunk'
                reply['choices'] = [dict(index=0, delta=dict(role='assistant', content=content), finish_reason='stop')]
                self.wfile.write(('data: '+json.dumps(reply)+'\n\ndata: [DONE]\n\n').encode())
            else:
                self.send_header('Content-Type', 'application/json'); self.end_headers()
                self.wfile.write(json.dumps(reply).encode())

    server = ThreadingHTTPServer(('127.0.0.1', 0), Model)
    thread = threading.Thread(target=server.serve_forever); thread.start()
    os.environ['U08_C0_SELECTION_JSON'] = json.dumps(dict(model='synthetic-c0-guards', provider='custom',
        base_url=f'http://127.0.0.1:{server.server_port}/v1', context_length=131072))
    report = dict(status='FAIL', case=args.case, boundary='LOCAL SYNTHETIC NEGATIVE CHECKS ONLY')
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            import check as capture
            from deploy.mimi_cli.ui26_host import bili_job_factory
            from gateway.run import _profile_runtime_scope
            from gateway.turn_lease import TurnLeaseTimeoutError
            from bili_api import BiliAPI
            from urllib.parse import urlsplit, parse_qs
            capture.PRIVATE_SOURCE = args.private_source.resolve()
            with factory(artifact_dir=root) as bindings:
                store = bindings.pop('store')
                identity = bindings['identity_provider']()
                original_host = bindings['api_host']
                home = bindings['configured_profile_home']
                admission = bindings['native_execution_scope']
                # Probe context-manager adapter must actually use native cap/lease.
                with admission():
                    try:
                        with admission():
                            raise AssertionError('native_cap_bypassed')
                    except RuntimeError as error:
                        assert str(error) == 'native_host_concurrency_limited'
                lease = admission.loop.run_until_complete(admission.leases.acquire(
                    bindings['session_id'], owner_key='synthetic-competing-turn', generation=100, timeout=1))
                try:
                    try:
                        with admission():
                            raise AssertionError('native_lease_bypassed')
                    except TurnLeaseTimeoutError:
                        pass
                finally:
                    assert admission.leases.release(lease)
                assert original_host.active_agent_work_count() == 0
                class CredentialHost:
                    def __getattr__(self, name):
                        return getattr(original_host, name)
                    def _profile_scope(self, profile):
                        assert profile == identity['profile_id']
                        return _profile_runtime_scope(home, prepared_secret_scope={'U08_C0_MODEL_KEY': 'synthetic-only'})
                bindings['api_host'] = CredentialHost()
                producer = root / 'capture'; producer.mkdir(mode=0o700)
                h = capture.SourceHarness(producer); h.batch = True; h.identity = identity
                capture.patch_stopped_copy(h.source)
                def fake_bili(request, timeout):
                    wire.append(request.method)
                    if request.method == 'GET':
                        bvid = parse_qs(urlsplit(request.full_url).query)['bvid'][0]
                        aid, mid = capture.BATCH_VIDEOS[bvid]
                        data = dict(bvid=bvid, aid=aid, owner=dict(mid=mid))
                    else:
                        data = None
                    return io.BytesIO(json.dumps(dict(code=0, data=data)).encode())
                api = BiliAPI(cookie='SYNTHETIC', csrf='SYNTHETIC', opener=fake_bili)
                bindings.pop('bind_fake_bili')(api)
                services, preferences, provider = (bindings.pop(k) for k in ('services', 'preferences', 'identity_provider'))
                job = bili_job_factory(services, preferences=preferences, identity_provider=provider,
                    account_mid=17, round_path=h.source/'bili_round.py', scoring_setup=dict(**bindings,
                        api=api, interests_provider=lambda _: ['Synthetic evidence'], artifact_dir=h.artifacts,
                        job_id='synthetic-negative-job', capture_id='synthetic-negative-attempt', threshold=7,
                        author_threshold=7, folder_id=99, round_runner=h.run_process))
                _, digest, _ = h.run(job['runner'].__self__)
                sources = list(job['captured_sources'](digest))
                cases = []
                for source, response_mode in zip(sources, ('rejected-json', 'unknown-503')):
                    mode = response_mode
                    before = len(requests)
                    try:
                        job['scoring'].consume(source, expected_identity=identity)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('negative_case_not_rejected')
                    again = job['scoring'].consume(source, expected_identity=identity)
                    assert again['status'] == 'unknown' and not again['allowed']
                    assert len(requests) - before == 1
                    cases.append(dict(case=mode, model_calls=1, replay='unknown', retried=False))
                assert not any(method == 'POST' for method in wire)
                assert store.conn.execute("SELECT COUNT(*) FROM ui26_preference_effects WHERE consumer='mimi_rating' AND status='unknown'").fetchone()[0] == 2
                report.update(status='PASS', cases=cases, model_calls=len(requests), real_bili_actions=0,
                    fake_bili_posts=0, native_cap_rejects=True, native_lease_timeout_rejects=True,
                    admission_reservations_drained=True)
    except Exception as error:
        report['error_type'] = type(error).__name__
        report['driver_error_lines'] = [frame.lineno for frame in traceback.extract_tb(error.__traceback__)
                                        if frame.filename == __file__]
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=5)
    report['server_closed'] = not thread.is_alive()
    report['requests'] = requests
    report['factory_sha256'] = hashlib.sha256((HERE/'host_factory.py').read_bytes()).hexdigest()
    report['lifecycle'] = json.loads((root/'factory-lifecycle.json').read_text())
    (HERE/'evidence'/f'{args.case}-result.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
