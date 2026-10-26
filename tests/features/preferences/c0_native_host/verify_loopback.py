"""Run the complete frozen c0_probe once, with a local synthetic HTTP provider.

Fresh explicit --case required; failed roots are never deleted/reused. Only
sanitized evidence is exported outside .private; no real environment is copied.
"""
from __future__ import annotations
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import threading

HERE = Path(__file__).resolve().parent
NATIVE_SHA = 'c07501ec411b5364e5b12b7258c25a6a4c758545'
STOP = Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED')
HARNESS = ('c0_probe.py', 'check.py', 'round_entry.py', 'fake_watch.py', 'fake_mcp.py', 'combined.py')
BACKEND_INPUTS = ('deploy/mimi_cli/ui26_host.py', 'deploy/mimi_cli/ui26_bili_scoring_host.py',
                  'deploy/mimi_cli/patch_bili_round_scoring.py', 'deploy/mimi-bili/ui26_scoring.py',
                  'deploy/mimi-bili/ui26_preferences.py', 'deploy/mimi-bili/bili_api.py',
                  'deploy/hermes/ui26_rating.py', 'core/assisthub_core/preferences.py',
                  'core/assisthub_core/store.py', 'core/assisthub_core/contracts.py',
                  'adapters/ui26_connections.py')
NATIVE_INPUTS = ('gateway/platforms/api_server.py', 'gateway/turn_lease.py', 'gateway/run.py',
                 'hermes_state.py', 'hermes_state_registry.py', 'hermes_constants.py',
                 'hermes_cli/profiles.py', 'hermes_cli/runtime_provider.py',
                 'hermes_cli/runtime_provider_custom.py', 'hermes_cli/timeouts.py',
                 'agent/agent_init.py', 'agent/client_lifecycle.py', 'agent/title_generator.py',
                 'agent/conversation_loop.py', 'run_agent.py')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend-root', required=True, type=Path)
    parser.add_argument('--native-root', required=True, type=Path)
    parser.add_argument('--native-archive', required=True, type=Path)
    parser.add_argument('--private-source', required=True, type=Path)
    parser.add_argument('--python', required=True, type=Path)
    parser.add_argument('--case', required=True)
    parser.add_argument('--correction', required=True, help='Why this fresh synthetic case is warranted')
    args = parser.parse_args()
    if STOP.exists():
        return 75
    if not args.case.replace('-', '').isalnum():
        raise ValueError('simple_explicit_case_required')
    backend, native = args.backend_root.resolve(), args.native_root.resolve()
    case = HERE / '.private' / args.case
    case.mkdir(parents=True, mode=0o700, exist_ok=False)
    probe = case / 'probe'
    probe.mkdir(mode=0o700)
    for relative in ('home', 'hermes'):
        (probe / relative).mkdir(mode=0o700)
    stage = case / 'backend'
    stage.mkdir()
    harness = stage / 'tests/ui26/scoring_host'
    harness.mkdir(parents=True)
    # Only the mutable harness is copied. Backend/native are read-only imported
    # via links; precise consumed source hashes are checked again after the run.
    for child in backend.iterdir():
        if child.name not in ('tests', '.git', '.env', '.local'):
            (stage / child.name).symlink_to(child, target_is_directory=child.is_dir())
    paths = {f'backend/{name}': backend / name for name in BACKEND_INPUTS}
    paths.update({f'native/{name}': native / name for name in NATIVE_INPUTS})
    for name in HARNESS:
        origin = backend / 'tests/ui26/scoring_host' / name
        data = origin.read_bytes()
        (harness / name).write_bytes(data)
        paths['harness/' + name] = origin
        if sha(origin) != sha(harness / name):
            raise ValueError('harness_changed_during_snapshot')
    hashes = {name: sha(path) for name, path in paths.items()}
    # The extracted source has no .git; do not misreport its parent's UI HEAD.
    # Compare the actual critical native bytes to the existing pinned archive.
    with tarfile.open(args.native_archive) as archive:
        for name in NATIVE_INPUTS:
            matches = [m for m in archive.getmembers() if m.isfile() and m.name.endswith('/' + name)]
            if len(matches) != 1:
                raise ValueError('native_archive_member_required')
            if hashlib.sha256(archive.extractfile(matches[0]).read()).hexdigest() != hashes['native/' + name]:
                raise ValueError('native_differs_from_pinned_archive')
    manifest = dict(case=args.case, correction=args.correction, native_ref=NATIVE_SHA,
                    native_archive_sha256=sha(args.native_archive), python=str(args.python),
                    harness_snapshot=True, source_sha256=hashes,
                    factory_sha256=sha(HERE / 'host_factory.py'), verifier_sha256=sha(Path(__file__)))
    (case / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    observations = []
    errors = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({'data': [{'id': 'synthetic-c0-selected', 'context_length': 131072}]}).encode())

        def do_POST(self):
            try:
                request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert self.path == '/v1/chat/completions'
                assert request['model'] == 'synthetic-c0-selected'
                assert not request.get('tools') and not request.get('functions')
                cap = request.get('max_tokens', request.get('max_completion_tokens'))
                assert type(cap) is int and 0 < cap <= 2048
                raw = next(m['content'] for m in reversed(request['messages']) if m['role'] == 'user')
                data = json.loads(raw[raw.index('{'):])
                bvid = data['video_identity']['bvid']
                assert bvid not in [r['bvid'] for r in observations]

                def grade(records):
                    return dict(score=8 if records else None,
                                reason='Synthetic bounded evidence' if records else 'Author evidence unknown',
                                evidence=[dict(ref=records[0]['ref'], quote=records[0]['text'][:40])] if records else [])

                content = json.dumps(dict(schema='mimi.bili.rating.v1', source=data['source'],
                                          video=grade(data['content_data']), author=grade(data['author_data'])))
                observations.append(dict(bvid=bvid, author_has_evidence=bool(data['author_data']),
                                         max_tokens=cap, tools_empty=True, model=request['model']))
                reply = dict(id='synthetic-c0-reply', object='chat.completion', created=0, model=request['model'],
                             choices=[dict(index=0, message=dict(role='assistant', content=content), finish_reason='stop')],
                             usage=dict(prompt_tokens=10, completion_tokens=10, total_tokens=20))
                self.send_response(200)
                if request.get('stream'):
                    self.send_header('Content-Type', 'text/event-stream')
                    self.end_headers()
                    reply['object'] = 'chat.completion.chunk'
                    reply['choices'] = [dict(index=0, delta=dict(role='assistant', content=content), finish_reason='stop')]
                    self.wfile.write(('data: ' + json.dumps(reply) + '\n\ndata: [DONE]\n\n').encode())
                else:
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps(reply).encode())
            except Exception as error:
                errors.append(type(error).__name__)
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error":{"message":"synthetic_contract_rejected"}}')

    server = ThreadingHTTPServer(('127.0.0.1', 0), Model)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    selection = dict(model='synthetic-c0-selected', provider='custom',
                     base_url=f'http://127.0.0.1:{server.server_port}/v1', context_length=131072)
    command = [str(args.python), '-s', '-c',
               # Audit only restricts the local test's network, not model selection.
               'import sys,runpy\n'
               'def audit(event,args):\n'
               ' if event=="socket.connect" and isinstance(args[1],tuple) and args[1][0] not in ("127.0.0.1","::1"):\n'
               '  raise PermissionError("loopback_only")\n'
               ' if event=="socket.getaddrinfo" and args[0] not in ("127.0.0.1","::1","localhost",None):\n'
               '  raise PermissionError("loopback_dns_only")\n'
               'sys.addaudithook(audit)\n'
               'script=sys.argv.pop(1);runpy.run_path(script,run_name="__main__")',
               str(harness / 'c0_probe.py'), '--backend-root', str(stage), '--native-root', str(native),
               '--private-source', str(args.private_source.resolve()), '--host-factory', 'host_factory:factory',
               '--artifact-dir', str(probe), '--deadline-seconds', '120']
    env = dict(PATH='/usr/bin:/bin', LANG='en_US.UTF-8', HOME=str(probe / 'home'), HERMES_HOME=str(probe / 'hermes'),
               PYTHONPATH=str(HERE), PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
               U08_C0_SELECTION_JSON=json.dumps(selection))
    reader, writer = os.pipe()
    os.write(writer, b'{"U08_C0_MODEL_KEY":"synthetic-loopback-only"}')
    os.close(writer)
    command += ['--credential-fd', str(reader)]
    result = None
    try:
        if STOP.exists():
            return 75
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                pass_fds=(reader,), timeout=140, cwd=case)
    finally:
        os.close(reader)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    # Never export child/native raw output: only validated protocol fields.
    try:
        child = json.loads(result.stdout)
        child = {k: v for k, v in child.items() if k in ('status', 'error_type', 'code', 'automatic_retry', 'evidence', 'real_bili_actions')}
    except (ValueError, TypeError):
        child = dict(status='FAIL', code='child_output_not_sanitized_protocol')
    unchanged = hashes == {name: sha(path) for name, path in paths.items()}
    summary = dict(case=args.case, probe_exit=result.returncode, probe=child, requests=observations,
                   synthetic_http_errors=errors, source_unchanged=unchanged, server_closed=not thread.is_alive(),
                   boundary='LOCAL SYNTHETIC LOOPBACK ONLY; no real provider proof', automatic_retry=False)
    lifecycle_path = probe / 'factory-lifecycle.json'
    if lifecycle_path.exists():
        summary['lifecycle'] = json.loads(lifecycle_path.read_text())
    if result.returncode == 0:
        native_db = probe / 'hermes/profiles/synthetic-profile/state.db'
        with sqlite3.connect('file:' + str(native_db) + '?mode=ro', uri=True) as db:
            rows = db.execute("SELECT user_id,profile_name,session_key,model FROM sessions WHERE id='synthetic-analysis'").fetchall()
            summary['native_owner_bound'] = rows == [('synthetic-owner', 'synthetic-profile', 'synthetic-c0-native-key', 'synthetic-c0-selected')]
            summary['native_message_count'] = db.execute('SELECT COUNT(*) FROM messages').fetchone()[0]
        with sqlite3.connect('file:' + str(probe / 'core.db') + '?mode=ro', uri=True) as db:
            summary['core_cached_scores'] = db.execute("SELECT COUNT(*) FROM ui26_preference_effects WHERE consumer='mimi_rating' AND status='succeeded'").fetchone()[0]
        summary['probe_summary'] = json.loads((probe / 'sanitized-summary.json').read_text())
    summary['status'] = 'PASS' if (result.returncode == 0 and unchanged and not errors and len(observations) == 3
        and sum(r['author_has_evidence'] for r in observations) == 1 and summary.get('native_owner_bound')
        and summary.get('native_message_count') == 6 and summary.get('core_cached_scores') == 3
        and summary.get('lifecycle', {}).get('closed') and not thread.is_alive()) else 'FAIL'
    evidence = HERE / 'evidence'
    evidence.mkdir(exist_ok=True)
    (evidence / (args.case + '-manifest.json')).write_text(json.dumps(manifest, indent=2) + '\n')
    (evidence / (args.case + '-result.json')).write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))
    return 0 if summary['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
