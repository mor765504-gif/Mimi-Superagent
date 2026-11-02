#!/usr/bin/env python3
"""Bounded U23 -> U01/native/Core + U26 request observation, synthetic data only.

Default --fake-model has an enforced loopback network boundary. C0 alone may
select --live-model and pass the existing model credential through inherited FD.
No discovery of account configuration, provider keys or production profiles.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

HERE = Path(__file__).resolve().parent
UI = '9f2cf3c557120845dfb63f5417c866c744c520a3'
BACKEND = '6f143bb16ac6865a4e261a20edd49982d9d282e2'
NATIVE = 'c07501ec411b5364e5b12b7258c25a6a4c758545'


def hashes(roots):
    result = {}
    for label, root in roots.items():
        for path in root.rglob('*'):
            if label == 'harness' and path.parent != root:
                continue
            if path.is_file() and path.suffix in ('.py', '.js', '.mjs', '.json', '.md', '.html', '.css', '.sql') and not any(p in ('.git', '__pycache__', 'node_modules', '.local') for p in path.relative_to(root).parts):
                result[label + '/' + str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('ui-root', 'backend', 'native', 'state-root', 'out'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--ui-input', default=UI)
    p.add_argument('--backend-input', default=BACKEND)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--fake-model', action='store_true')
    mode.add_argument('--live-model', action='store_true', help='C0 only: actual selected model, no output rewriting')
    p.add_argument('--model'); p.add_argument('--provider'); p.add_argument('--base-url')
    p.add_argument('--credential-fd', type=int); p.add_argument('--context-length', type=int)
    p.add_argument('--port', type=int, default=0)
    p.add_argument('--serve-only', action='store_true', help='C0 drives the same browser separately')
    p.add_argument('--session-token-output-fd', type=int)
    p.add_argument('--_child', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_args()
    stop = Path(os.environ.get('UI26_STOP_REQUEST_FILE', str(Path.home()/'.control-plane/failover/STOP_REQUESTED')))
    if stop.exists(): p.error('STOP_REQUESTED')
    state, out, ui, backend, native = [getattr(a, k).resolve() for k in ('state_root', 'out', 'ui_root', 'backend', 'native')]
    if not state.is_relative_to(Path('/tmp').resolve()) or state == Path('/tmp').resolve(): p.error('fresh private /tmp state required')
    if (native/'.ui26-isolated-native').read_text().strip() != NATIVE: p.error('marked pinned private native source required')
    for root, sha in ((ui, a.ui_input), (backend, a.backend_input)):
        marker = root/'.u23-fixed-input'
        if marker.exists() and marker.read_text().strip() != sha: p.error('fixed input marker mismatch')
    if a.fake_model and any((a.model, a.provider, a.base_url, a.credential_fd is not None)): p.error('fixture has no credential/provider overrides')
    if a.live_model and (not all((a.model, a.provider, a.base_url)) or a.credential_fd is None or not a.context_length or a.context_length < 64000): p.error('C0 model/provider/base URL/context >= 64000 and credential FD required')
    if a.credential_fd is not None and a.credential_fd < 3: p.error('credential FD >= 3 required')
    if a.serve_only and a.session_token_output_fd is None: p.error('serve-only requires separate session token output FD')
    if a.session_token_output_fd is not None and (a.session_token_output_fd < 3 or a.session_token_output_fd == a.credential_fd): p.error('distinct token FD >= 3 required')
    if not a._child:
        if state.exists() and any(state.iterdir()): p.error('preserve old state; choose a fresh empty directory')
        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        out.mkdir(parents=True, exist_ok=True, mode=0o700)
        if (out/'launcher-report.json').exists(): p.error('preserve old report; choose a fresh output directory')
        (state/'home').mkdir(mode=0o700); (state/'hermes').mkdir(mode=0o700)
        env = {k: os.environ[k] for k in ('PATH', 'LANG', 'LC_ALL', 'TZ', 'TMPDIR', 'CHROME_BIN') if k in os.environ}
        env.update(HOME=str(state/'home'), HERMES_HOME=str(state/'hermes'), PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1',
                   UI26_ISOLATED='1', HF_HUB_OFFLINE='1', LITELLM_LOCAL_MODEL_COST_MAP='true', HERMES_SAFE_MODE='1', UI26_STOP_REQUEST_FILE=str(stop))
        for fd in (a.credential_fd, a.session_token_output_fd):
            if fd is not None: os.set_inheritable(fd, True)
        os.execve(sys.executable, [sys.executable, '-s', str(Path(__file__).resolve()), *sys.argv[1:], '--_child'], env)
    # Native diagnostic errors can contain endpoint URLs. Never persist native
    # stdout/stderr; publish only the explicitly sanitized structured report.
    control = os.fdopen(os.dup(1), 'w', buffering=1)
    with open(os.devnull, 'w') as sink:
        os.dup2(sink.fileno(), 1); os.dup2(sink.fileno(), 2)
    import logging
    logging.disable(logging.CRITICAL)
    report = dict(status='FAIL', boundary='LOCAL_MODEL_HTTP_FIXTURE' if a.fake_model else 'C0_SELECTED_LIVE_MODEL',
                  inputs=dict(ui=a.ui_input, backend=a.backend_input, native=NATIVE), state=str(state), evidence=str(out),
                  candidate_ids='fixed archive markers where present; otherwise C0 supplied, file hashes retained',
                  production_changes=False, credential_logged=False)
    invocation = [sys.executable, str(Path(__file__).resolve())]
    arguments = [v for v in sys.argv[1:] if v != '--_child']
    for index, value in enumerate(arguments):
        invocation.append('<C0-selected endpoint; never recorded>' if index and arguments[index-1] == '--base-url' else value)
    report.update(command=invocation, changed_sources=[str(HERE/name) for name in
                  ('run_goal_native.py', 'goal-native-browser.mjs', 'request_observer.py', 'goal_model_leaf.py', 'check_goal_split.py')],
                  report_path=str(HERE/'U23-a2.md'), replay='same command, fresh --state-root and --out; C0 provides actual candidate IDs',
                  prior_harness_findings='a2-local-01: materials host unconfigured; a2-local-02: output files included in source manifest; a2-local-04: native diagnostics retained fixture endpoint; retained separately',
                  live_model_status='NOT_RUN_BY_WORKER' if a.fake_model else 'C0_SELECTED_LIVE_MODEL_REQUESTED')
    store = host = server = cleanup = leaf = restore = None
    credential = None
    session_token = None
    base_url = None
    try:
        if a.fake_model:
            # Fail closed even if a native metadata helper attempts a network fetch.
            import ipaddress
            def local_only(event, args):
                if event == 'socket.connect' and isinstance(args[1], tuple):
                    if not ipaddress.ip_address(args[1][0]).is_loopback: raise PermissionError('loopback only')
            sys.addaudithook(local_only)
        private_native = state/'native-source'
        shutil.copytree(native, private_native, ignore=shutil.ignore_patterns('.git', '__pycache__', '*.pyc'))
        os.chdir(state)
        sys.path[:0] = [str(private_native), str(backend), str(backend/'core'), str(backend/'deploy/hermes'), str(ui), str(ui/'tests/integration/ui26'), str(HERE)]
        from deploy.mimi_cli.ui26_host import prepare_native_sources
        prepare_native_sources(private_native)
        from assisthub_core.store import Store
        from assisthub_core.service_host import CoreServiceHost
        from server.app import create_server
        from model_host import build, SELECTOR
        from request_observer import RequestObserver
        roots = dict(ui=ui, backend=backend, native=private_native, harness=HERE)
        before = hashes(roots)
        (out/'source-hashes-before.json').write_text(json.dumps(before, indent=2)+'\n')
        if a.fake_model:
            from goal_model_leaf import GoalModelLeaf
            leaf = GoalModelLeaf()
            model, provider, base_url, credential = 'gpt-4o-mini', 'custom', leaf.url, 'u23-model-http-fixture'
        else:
            model, provider, base_url = a.model, a.provider, a.base_url
            with os.fdopen(a.credential_fd) as handle: credential = handle.read(16385).strip()
            if not credential or len(credential) > 16384: raise ValueError('invalid credential handle')
        observer = RequestObserver(ui/'prompts/genui/catalog.generated.json', out/'model-request-proof.json')
        restore = observer.install()
        store = Store(state/'core.db', state/'blobs')
        host = CoreServiceHost(store, scopes={})
        # model_host's private YAML is for native tool/runtime policy. Its agent
        # factory already closes over the explicit selected endpoint in memory.
        # Sanitize ONLY this harness's initial config serialization BEFORE write
        # (native config reads otherwise back up its original bytes). This never
        # modifies agent kwargs, system prompt, wire request or model response.
        import yaml
        from unittest.mock import patch
        config_path = state/'hermes/config.yaml'
        write_text = Path.write_text
        def private_config_write(path, data, *args, **kwargs):
            if path.resolve() == config_path:
                config = yaml.safe_load(data)
                config['model'].pop('base_url', None)
                data = yaml.safe_dump(config)
            return write_text(path, data, *args, **kwargs)
        with patch.object(Path, 'write_text', private_config_write):
            app, cleanup = build(host, ui, state, model=model, provider=provider, base_url=base_url, credential=credential,
                                 context_length=128000 if a.fake_model else a.context_length,
                                 materials=dict(allowed_mimes=['text/plain', 'image/png']))
        session_token = app.test_boundary['token']
        # An isolated HOST-owned capability resolver, no profile/global edits.
        # Same actual injector/U01/native code consumes it on both sessions.
        app.services['gu_injection'].capability_provider = lambda auth, sid: dict(
            channel='ui26' if sid == 'session-a' else 'isolated-text', supports_ui=sid == 'session-a', supports_app=False)
        server = create_server(app, a.port)
        report['port'] = server.server_port
        if a.session_token_output_fd is not None:
            with os.fdopen(a.session_token_output_fd, 'w') as handle: handle.write(app.test_boundary['token']+'\n')
        if a.serve_only:
            control.write(json.dumps(dict(status='READY', port=server.server_port, evidence=str(out)))+'\n')
            try: server.serve_forever()
            except KeyboardInterrupt: pass
        else:
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            reader, writer = os.pipe()
            os.write(writer, (app.test_boundary['token']+'\n').encode()); os.close(writer)
            command = ['node', str(HERE/'goal-native-browser.mjs'), '--base-url', 'http://127.0.0.1:'+str(server.server_port),
                       '--token-fd', str(reader), '--out', str(out), '--model-mode', report['boundary'],
                       '--ui-input', a.ui_input, '--backend-input', a.backend_input]
            report['browser_command'] = command
            try:
                result = subprocess.run(command, pass_fds=(reader,), capture_output=True, timeout=300)
                report['browser_exit'] = result.returncode
                # Do not persist subprocess stderr (contains arbitrary runtime text).
                assert result.returncode == 0, 'browser proof failed; see browser-report.json'
            finally:
                os.close(reader); server.shutdown(); thread.join(5)
        native_runtime = app.test_boundary['native']
        rows = [dict(row) for row in native_runtime.db._read_all('SELECT id,session_id,role FROM messages ORDER BY id')]
        report['native_rows'] = rows
        assert all(sum(r['session_id'] == sid and r['role'] == role for r in rows) == 1
                   for sid in ('session-a', 'session-b') for role in ('user', 'assistant'))
        assert len(rows) == 4
        assert native_runtime.agent_checks and all(c['native_AIAgent'] and c['tools'] == 0 and c['toolsets'] == [] for c in native_runtime.agent_checks)
        report['native_AIAgents'] = len(native_runtime.agent_checks)
        proof = observer.records
        assert len(proof) == 2, 'expected one actual model HTTP request per goal'
        identity = app.services['ui26.identity_for'](SELECTOR)
        for sid, record in zip(('session-a', 'session-b'), proof):
            user = native_runtime.db._read_all('SELECT content FROM messages WHERE session_id=? AND role=?', (sid, 'user'))[0]
            snapshot = json.loads(user['content'].split('\n', 1)[1])
            current = app.services['mimi_goals'].call('get_goal', dict(goal_id=snapshot['goal_id']), identity)['goal']
            expected = {k: current[k] for k in ('goal_id', 'version', 'title', 'sub', 'steps')}
            assert snapshot == expected
            caps = app.services['gu_injection'].describe(identity, sid)
            assert record['goal_id'] == snapshot['goal_id']
            assert record['goal_version'] == snapshot['version']
            assert record['capability_block_count'] == 1 and record['canonical_block_equal']
            assert record['capabilities'] == caps['capabilities']
            assert record['catalog_digest'] == caps['catalog_digest']
            assert record['bundle_digest'] == caps['bundle_digest']
            assert record['tools_count'] == 0 and record['max_tokens'] == 4096
        browser = None
        if (out/'browser-report.json').exists():
            browser = json.loads((out/'browser-report.json').read_text())
            assert browser['status'] == 'PASS'
            assert [t['goal_before']['goal_id'] for t in browser['turns']] == [r['goal_id'] for r in proof]
        else:
            assert a.serve_only, 'browser report missing'
        report['acceptance_scope'] = 'HOST_NATIVE_POSTFLIGHT_ONLY_JOIN_C0_BROWSER_REPORT' if browser is None else 'HOST_AND_BROWSER_LOCAL_COMBINED'
        after = hashes(roots)
        (out/'source-hashes-after.json').write_text(json.dumps(after, indent=2)+'\n')
        assert before == after, 'source changed during probe'
        report.update(status='PASS', checks=len(browser['checks']) if browser else None, model_requests=len(proof), native_rows_exact=True,
                      source_unchanged=True, model_output_rewritten=False, fixture_model_calls=leaf.calls if leaf else None,
                      effective_tools=[], channels='browser + isolated text capability; no external channel transport')
    except BaseException as error:
        report.update(error_type=type(error).__name__)
        # Only harness-owned assertion messages, never native/provider errors.
        if isinstance(error, AssertionError) and str(error) in ('browser proof failed; see browser-report.json', 'expected one actual model HTTP request per goal', 'source changed during probe'):
            report['error'] = str(error)
    finally:
        if server: server.server_close()
        if cleanup: cleanup()
        if host: host.material_authority.close()
        if store: store.close()
        if leaf: leaf.close()
        if restore: restore()
        scan_roots = [state, out]
        browser_path = out/'browser-report.json'
        if browser_path.exists():
            scan_roots.append(Path(json.loads(browser_path.read_text())['profile']))
        needles = {k: v.encode() for k, v in dict(model_credential=credential, session_token=session_token,
                                                 selected_model_endpoint=base_url).items() if v}
        persisted = {k: False for k in needles}
        for directory in scan_roots:
            for file in directory.rglob('*'):
                if file.is_file() and not file.is_relative_to(state/'native-source'):
                    data = file.read_bytes()
                    for key, needle in needles.items():
                        persisted[key] |= needle in data
        report.update({k+'_persisted': v for k, v in persisted.items()})
        if any(persisted.values()): report['status'] = 'FAIL'
        credential = None
        session_token = None
        report['exit_code'] = 0 if report['status'] == 'PASS' else 1
        (out/'launcher-report.json').write_text(json.dumps(report, indent=2)+'\n')
        control.write(json.dumps(report)+'\n')
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
