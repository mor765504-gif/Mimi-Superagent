"""Synthetic regression fixtures only; these tests are not live product acceptance."""
import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from engineering.parallel_control.run_closure_verification import _evaluate_ret02_web_entry
from tools.acceptance import check_web_browser_entry as web

SHA = 'a' * 40


def guest():
    return {'candidate_sha': SHA, 'live_wpe_e2e_navigation_and_input': True,
            'live_guest_currently_running': True, 'guest_probe': {'wpe_ready': True},
            'live_wpe_e2e_evidence': {'ok': True}}


def fixture_observations():
    """Explicit fake transcript for validating rejection rules, never a live receipt."""
    sid, nonce, value = 'isolated-test-session', 'b' * 32, 'c' * 24
    handle = 'd' * 32
    target = 'http://test.invalid:8080/' + nonce
    events = []
    def event(op, request, response, status=200, authenticated=True):
        events.append({'method': 'POST', 'path': '/api/features/browser_runtime/' + op,
                       'request': request, 'response': response, 'status': status,
                       'authenticated': authenticated})
    events.append({'method': 'GET', 'path': '/', 'status': 200, 'authenticated': True})
    event('context', {'session_id': sid}, {}, 401, False)
    event('context', {'session_id': sid}, {'version': 'browser-ui/1', 'session_id': sid, 'availability': 'available'})
    events.append({'method': 'POST', 'path': '/api/features/target_role/sessions/' + sid + '/chat/stream',
                   'request': {'message': 'navigate ' + target}, 'status': 200, 'authenticated': True})
    def state(generation, control):
        return {'version': 'browser-ui/1', 'handle': handle, 'generation': generation,
                'status': 'confirmed', 'control': control, 'viewport': {'width': 128, 'height': 128}}
    bound = {'handle': handle, 'generation': 2}
    event('open', {'session_id': sid}, state(1, 'agent'))
    event('takeover', {'handle': handle, 'generation': 1}, state(2, 'self'))
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))
    raw = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 128, 128, 8, 2, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress((b'\0' + b'\0\0\0' * 128) * 128)) + chunk(b'IEND', b''))
    frame = {'state': state(2, 'self'), 'frame': {'mime': 'image/png', 'width': 128, 'height': 128,
                                               'data_base64': base64.b64encode(raw).decode()}}
    event('frame', bound, frame)
    event('input', {**bound, 'kind': 'click', 'x': 40, 'y': 40}, state(2, 'self'))
    for char in value:
        event('input', {**bound, 'kind': 'key', 'key': char}, state(2, 'self'))
    event('input', {**bound, 'kind': 'click', 'x': 40, 'y': 100}, state(2, 'self'))
    event('frame', bound, frame)
    event('release', bound, state(3, 'agent'))
    event('disconnect', {'handle': handle, 'generation': 3}, {'released': False})
    obs = {'candidate_sha': SHA, 'session_id': sid, 'challenge': nonce, 'expected_value': value,
           'target_url': target, 'host_events': events, 'target_events': [
               {'method': 'GET', 'path': '/' + nonce, 'status': 200},
               {'method': 'POST', 'path': '/' + nonce, 'status': 200, 'body': {'challenge': nonce, 'value': value}}]}
    return obs, raw


def build_fixture(sources):
    """Fabricated build attestation solely for gate regression tests."""
    return {'status': 'VERIFIED', 'method': web.BUILD_METHOD, 'candidate_sha': SHA,
            'source_identity': web.source_identity(sources), 'tree_identity': 'f' * 64,
            'served_js_sha256': sources[web.BUILD_JS], 'latest_source_mtime': 100.0,
            'clean_head': True, 'same_user': True, 'normal_product_argv': True,
            'cwd_matches_checkout': True, 'pid': 1234, 'port': 18266, 'started_epoch': 200}


def write_fixture(directory, *, status='PASS', mutate=None):
    obs, raw = fixture_observations()
    if mutate:
        mutate(obs)
    projection = web.ObservationProjection()
    for event in obs['host_events']:
        event['request'] = projection.request(event.get('request'))
        if 'response' in event:
            event['response'] = projection.response(event['path'], event['response'])
    (directory / 'observations.json').write_text(json.dumps(obs))
    for name in ('before.png', 'after.png'):
        (directory / name).write_bytes(raw)
    doc = {'schema': web.SCHEMA, 'candidate_sha': SHA, 'entry_point_kind': web.ENTRY, 'status': status,
            'source_digests': {p: web.digest((web.ROOT / p).read_bytes()) for p in web.SOURCES},
            'artifact_digests': {name: {'sha256': web.digest((directory / name).read_bytes()), 'exists': True}
                                 for name in ('observations.json', 'before.png', 'after.png')}}
    identity = build_fixture(doc['source_digests'])
    doc['running_build_checks'] = {'before': identity, 'after': dict(identity)}
    doc['environment'] = {'web_host': 'http://127.0.0.1:18266'}
    return doc


def evaluate(directory, doc, **kwargs):
    return _evaluate_ret02_web_entry(code_ok=kwargs.get('code_ok', True),
                                    guest_doc=kwargs.get('guest_doc', guest()), product_doc=doc,
                                    expected_sha=SHA, receipt_dir=directory)


# This list deliberately does not derive from SOURCES: omission must break a test.
CRITICAL_SOURCES = (
    'deploy/mimi_cli/mimi_collaboration_features.py',
    'deploy/mimi_cli/mimi_product_runtime.py',
    'deploy/mimi_cli/native_browser_bridge.py',
    'deploy/mimi_cli/mimi_kernel.py',
    'deploy/mimi_cli/ui26_host.py',
    'deploy/mimi_cli/native_prepare.py',
    'deploy/mimi_cli/native_turn_entry.py',
    'deploy/hermes/ui26_native_turn.py',
    'deploy/hermes/patch_hermes_ui26_native_turn.py',
    'deploy/mimi_cli/config.py',
    'deploy/mimi.example.json',
    'deploy/lima/mimi-v18-guest.yaml',
    'adapters/browser_runtime/lima_webdriver.py',
    'adapters/browser_runtime/wpe_guest_agent.py',
    'frontend/server/features/target_role/feature.py',
    'frontend/server/features/target_role/hermes.py',
)


class V18WebBrowserGateTests(unittest.TestCase):
    def test_guest_only_never_connects_product(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for doc in (None, {'candidate_sha': SHA, 'product_entry_connected': True, 'status': 'PASS'}, guest()):
            result = evaluate(tmp_path, doc)
            assert result['status'] == 'UNVERIFIED'
            assert result['isolated_guest_transport_verified']
            assert not result['product_entry_connected']

    def test_verified_transcript_connects_but_does_not_replace_guest(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = write_fixture(tmp_path)
        assert evaluate(tmp_path, doc)['status'] == 'PASS'
        assert evaluate(tmp_path, doc)['product_entry_connected']
        assert evaluate(tmp_path, doc, guest_doc=None)['status'] == 'UNVERIFIED'
        assert evaluate(tmp_path, doc, code_ok=False)['status'] == 'FAIL'
        assert evaluate(tmp_path, doc, guest_doc={**guest(), 'candidate_sha': 'f' * 40})['status'] == 'UNVERIFIED'

    def test_real_readback_and_auth_sequence_required(self):
        cases = [
            lambda o: o['target_events'].pop(),
            lambda o: o['target_events'][1]['body'].update(value='wrong'),
            lambda o: o['target_events'][1]['body'].update(challenge='old-challenge'),
            lambda o: o['host_events'][2].update(authenticated=False),
            lambda o: o['host_events'][1].update(status=200),
            lambda o: o['host_events'][5]['response'].update(control='agent'),
            lambda o: o['host_events'][7]['request'].update(generation=1),
            lambda o: o['host_events'][7]['response'].update(status='unknown'),
            lambda o: o['host_events'].pop(3),
            lambda o: o['host_events'][-2]['response'].update(control='self'),
            lambda o: o['host_events'][-1]['request'].update(generation=2),
            lambda o: o['host_events'][6]['response']['frame'].update(data_base64='AAAA'),
        ]
        for index, mutation in enumerate(cases):
            with self.subTest(mutation_index=index), tempfile.TemporaryDirectory() as directory:
                tmp_path = Path(directory)
                doc = write_fixture(tmp_path, mutate=mutation)
                result = evaluate(tmp_path, doc)
                assert result['status'] == 'UNVERIFIED'
                assert not result['product_entry_connected']

    def test_provenance_is_preserved(self):
        for kind in ['candidate', 'source', 'artifact', 'missing', 'observation_candidate']:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                tmp_path = Path(directory)
                doc = write_fixture(tmp_path)
                if kind == 'candidate':
                    doc['candidate_sha'] = 'e' * 40
                elif kind == 'source':
                    doc['source_digests'][web.SOURCES[0]] = '0' * 64
                elif kind == 'artifact':
                    (tmp_path / 'before.png').write_bytes(b'tampered')
                elif kind == 'missing':
                    (tmp_path / 'observations.json').unlink()
                else:
                    doc = write_fixture(tmp_path, mutate=lambda o: o.update(candidate_sha='e' * 40))
                assert evaluate(tmp_path, doc)['status'] == 'UNVERIFIED'

    def test_actual_failed_attempt_remains_fail(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = write_fixture(tmp_path, status='FAIL', mutate=lambda o: o.update(failure='target_input_timeout'))
        result = evaluate(tmp_path, doc)
        assert result['status'] == 'FAIL'
        assert not result['product_entry_connected']
        # No HTTP response is still an attempted, failed connection.
        doc = write_fixture(tmp_path, status='FAIL', mutate=lambda o: o.update(
            host_events=[{'path': '/', 'status': None}], failure='URLError:execution_error'))
        assert evaluate(tmp_path, doc)['status'] == 'FAIL'

    def test_missing_configuration_creates_only_unverified_new_receipt(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        directory = tmp_path / 'new-run'
        args = argparse.Namespace(output_dir=directory, candidate_sha=SHA, cookie_file=None,
                                  host_url='', session_id='')
        doc = web.run(args)
        assert doc['status'] == 'UNVERIFIED'
        assert evaluate(directory, doc)['status'] == 'UNVERIFIED'
        with self.assertRaises(FileExistsError):
            web.run(args)

    def test_transport_failure_recorded_without_secret(self):
        client = web.HostClient('http://test.invalid', 'secret-cookie', 1)
        with patch.object(client.opener, 'open', side_effect=OSError('transport failed')):
            with self.assertRaises(OSError):
                client.call('/')
        assert client.events == [{'method': 'GET', 'path': '/', 'authenticated': True, 'request': None, 'status': None}]
        assert 'secret-cookie' not in json.dumps(client.events)

    def test_help_and_optimized_mode_use_supported_entry(self):
        script = web.ROOT / web.SOURCES[0]
        result = subprocess.run([sys.executable, str(script), '--help'], capture_output=True, text=True)
        assert result.returncode == 0
        assert '--cookie-file' in result.stdout and 'ret02-web-browser/' in result.stdout
        result = subprocess.run([sys.executable, '-O', str(script), '--candidate-sha', SHA,
                                 '--output-dir', '/unused'], capture_output=True, text=True)
        assert result.returncode == 2
        assert 'optimized Python' in result.stderr

    def test_malformed_artifacts_are_unverified(self):
        for bad in [None, [], {'host_events': [None]}]:
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as directory:
                tmp_path = Path(directory)
                doc = write_fixture(tmp_path)
                path = tmp_path / 'observations.json'
                path.write_text(json.dumps(bad))
                doc['artifact_digests']['observations.json']['sha256'] = web.digest(path.read_bytes())
                assert evaluate(tmp_path, doc)['status'] == 'UNVERIFIED'

    def test_verifier_binds_explicit_candidate_checkout(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = write_fixture(tmp_path)
        result = _evaluate_ret02_web_entry(code_ok=True, guest_doc=guest(), product_doc=doc,
                                          expected_sha=SHA, receipt_dir=tmp_path, repo_root=tmp_path)
        assert result['status'] == 'UNVERIFIED'
        assert not result['product_entry_connected']

    def test_critical_source_manifest_is_complete(self):
        assert set(CRITICAL_SOURCES) <= set(web.SOURCES)

    def test_critical_source_change_invalidates_receipt(self):
        for source in web.SOURCES:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as directory:
                tmp_path = Path(directory)
                receipts = tmp_path / 'receipts'
                receipts.mkdir()
                doc = write_fixture(receipts)
                checkout = tmp_path / 'checkout'
                for name in web.SOURCES:
                    dest = checkout / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(web.ROOT / name, dest)
                assert web.validate_evidence(doc, expected_sha=SHA, receipt_dir=receipts, repo_root=checkout)['status'] == 'PASS'
                changed = checkout / source
                changed.write_bytes(changed.read_bytes() + b'\n# regression mutation\n')
                result = web.validate_evidence(doc, expected_sha=SHA, receipt_dir=receipts, repo_root=checkout)
                assert result['status'] == 'UNVERIFIED'
                assert result['reason'] == 'product_source_digest_mismatch:' + source
                assert not result['product_entry_connected']

    def test_optimized_direct_api_fails_before_work_and_never_accepts(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = write_fixture(tmp_path)
        (tmp_path / 'receipt.json').write_text(json.dumps(doc))
        code = """
import argparse, json, sys
from pathlib import Path
from tools.acceptance import check_web_browser_entry as w
root = Path(sys.argv[1])
doc = json.loads((root / 'receipt.json').read_text())
result = w.validate_evidence(doc, expected_sha=sys.argv[2], receipt_dir=root)
if result['status'] != 'UNVERIFIED' or result['reason'] != 'optimized_python_forbidden':
    raise SystemExit('optimized verifier accepted evidence')
for operation in (lambda: w.check_observations({}),
                  lambda: w.run(argparse.Namespace(output_dir=root / 'must-not-exist'))):
    try:
        operation()
    except ValueError as e:
        if str(e) != 'optimized_python_forbidden':
            raise
    else:
        raise SystemExit('optimized operation did not fail closed')
if (root / 'must-not-exist').exists():
    raise SystemExit('optimized runner created artifacts')
"""
        result = subprocess.run([sys.executable, '-O', '-c', code, str(tmp_path), SHA],
                                capture_output=True, text=True)
        assert result.returncode == 0, result.stderr + result.stdout

    def test_default_target_listens_only_on_loopback(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(web, 'run', return_value={'status': 'UNVERIFIED'}) as runner:
            assert web.main(['--candidate-sha', SHA, '--output-dir', str(tmp_path),
                             '--target-origin', 'http://host.lima.internal']) == 2
        args = runner.call_args.args[0]
        assert args.bind == '127.0.0.1'
        assert args.target_origin == 'http://host.lima.internal'

    def test_host_records_only_projection_and_returns_full_response(self):
        from io import BytesIO
        class Response(BytesIO):
            status = 200
        client = web.HostClient('http://test.invalid', 'secret-cookie', 1)
        _, png = fixture_observations()
        state = {'handle': 'secret-authorizing-handle', 'generation': 1, 'status': 'confirmed',
                 'control': 'self', 'viewport': {'width': 128, 'height': 128},
                 'url': 'https://private.invalid/?auth=secret-cookie', 'text': 'private webpage readback',
                 'cookies': ['secret-cookie']}
        frame = {'state': state, 'frame': {'mime': 'image/png', 'width': 128, 'height': 128,
                                          'data_base64': base64.b64encode(png).decode()}}
        with patch.object(client.opener, 'open', side_effect=[Response(json.dumps(state).encode()),
                                                            Response(json.dumps(frame).encode())]):
            assert client.call('/api/features/browser_runtime/open', {'session_id': 'test'}) == state
            assert client.call('/api/features/browser_runtime/frame',
                               {'handle': state['handle'], 'generation': 1}) == frame
        recorded = json.dumps(client.events)
        for secret in ('secret-cookie', state['handle'], state['url'], state['text'], 'data_base64',
                       frame['frame']['data_base64']):
            assert secret not in recorded
        opened, framed = client.events
        assert opened['response']['handle'] == framed['request']['handle'] == framed['response']['state']['handle']
        assert framed['response']['frame']['sha256'] == web.digest(png)

    def test_receipt_uses_private_directory_and_no_embedded_screenshots(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        args = argparse.Namespace(output_dir=tmp_path / 'run', candidate_sha=SHA, cookie_file=None,
                                  host_url='', session_id='')
        web.run(args)
        assert args.output_dir.stat().st_mode & 0o777 == 0o700
        doc = write_fixture(tmp_path)
        obs = json.loads((tmp_path / 'observations.json').read_text())
        assert 'data_base64' not in json.dumps(obs)
        assert 'd' * 32 not in json.dumps(obs)
        assert web.validate_evidence(doc, expected_sha=SHA, receipt_dir=tmp_path)['status'] == 'PASS'

    def test_unknown_attached_build_can_connect_but_never_pass_release(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = write_fixture(tmp_path)
        del doc['running_build_checks']
        doc['environment'] = {'host_build_identity': 'UNKNOWN'}
        for status in ('PASS', 'UNVERIFIED'):
            doc.update(status=status, product_action_status='PASS')
            result = evaluate(tmp_path, doc)
            assert result['status'] == 'UNVERIFIED'
            assert result['product_entry_connected']
            assert not result['fixed_running_build_verified']

    def test_running_build_incomplete_or_stale_is_unverified(self):
        cases = [
            {'candidate_sha': 'e' * 40}, {'clean_head': False}, {'same_user': False},
            {'cwd_matches_checkout': False}, {'normal_product_argv': False},
            {'started_epoch': 99}, {'served_js_sha256': '0' * 64},
            {'source_identity': '0' * 64}, {'tree_identity': 'unknown'}, {'pid': 0},
        ]
        for change in cases:
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                tmp_path = Path(directory)
                doc = write_fixture(tmp_path)
                for phase in ('before', 'after'):
                    doc['running_build_checks'][phase].update(change)
                result = evaluate(tmp_path, doc)
                assert result['status'] == 'UNVERIFIED'
                assert result['product_entry_connected']
                assert not result['fixed_running_build_verified']

    def test_changed_host_or_missing_after_probe_cannot_pass(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = write_fixture(tmp_path)
        doc['running_build_checks']['after']['pid'] += 1
        assert evaluate(tmp_path, doc)['status'] == 'UNVERIFIED'
        del doc['running_build_checks']['after']
        assert evaluate(tmp_path, doc)['status'] == 'UNVERIFIED'

    def test_release_rejects_nonliteral_loopback_before_cookie(self):
        for host in (
            'http://example.invalid:18266', 'http://localhost:18266', 'http://127.0.0.1',
            'http://user:secret@127.0.0.1:18266', 'http://127.0.0.1:18266/redirect', 'https://127.0.0.1:18266',
        ):
            with self.subTest(host=host):
                with patch.object(web, 'read_private_cookie') as cookie:
                    with self.assertRaises(ValueError):
                        web.host_origin(host, local=True)
                    cookie.assert_not_called()

    def test_cookie_is_private_regular_nofollow_and_not_proxied(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        private = tmp_path / 'cookie'
        private.write_text('secret-cookie')
        private.chmod(0o600)
        assert web.read_private_cookie(private) == 'secret-cookie'
        private.chmod(0o644)
        with self.assertRaises(ValueError):
            web.read_private_cookie(private)
        alias = tmp_path / 'alias'
        alias.symlink_to(private)
        with self.assertRaises(OSError):
            web.read_private_cookie(alias)
        with patch.dict(os.environ, {'http_proxy': 'http://proxy.invalid:80'}):
            client = web.HostClient('http://127.0.0.1:18266', 'secret-cookie', 1)
            assert not any(getattr(h, 'proxies', {}) for h in client.opener.handlers)

    def test_listener_scopes_inspection_and_matches_explicit_trusted_paths(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state, config = tmp_path / 'private state', tmp_path / 'private config.json'
        command = ('/runtime/venv/bin/python -m deploy.mimi_cli.mimi_harness start '
                   f'--state-root {state} --frontend-root {tmp_path}/frontend '
                   f'--config {config} --port 18266')
        outputs = [f'p1234\nu{os.geteuid()}\nn127.0.0.1:18266', f'p1234\nn{tmp_path}',
                   'Mon Nov 30 00:00:00 2026', command]
        with patch.object(web, '_command', side_effect=outputs) as probe:
            result = web._listener_identity(tmp_path, 'http://127.0.0.1:18266', state, config)
        assert result['pid'] == 1234
        calls = [c.args[0] for c in probe.call_args_list]
        assert '-iTCP:18266' in calls[0]
        assert all('1234' in c for c in calls[1:])
        for bad in (command.replace('--port 18266', '--port 18265'),
                    command + ' --unknown secret', command.replace(str(tmp_path / 'frontend'), '/stale/frontend')):
            with patch.object(web, '_command', side_effect=[*outputs[:3], bad]):
                with self.assertRaises(ValueError):
                    web._listener_identity(tmp_path, 'http://127.0.0.1:18266', state, config)

    def test_listener_rejects_other_users_wildcards_and_ambiguity(self):
        cases = [
            'p1234\nu99999999\nn127.0.0.1:18266',
            f'p1234\nu{os.geteuid()}\nn*:18266',
            f'p1234\nu{os.geteuid()}\nn127.0.0.1:18266\np1235\nu{os.geteuid()}\nn127.0.0.1:18266',
        ]
        for listener in cases:
            with self.subTest(listener=listener), tempfile.TemporaryDirectory() as directory:
                tmp_path = Path(directory)
                with patch.object(web, '_command', return_value=listener):
                    with self.assertRaisesRegex(ValueError, 'listener_not_unique_owned_loopback'):
                        web._listener_identity(tmp_path, 'http://127.0.0.1:18266', tmp_path, tmp_path / 'config')

    def test_checkout_checks_committed_bytes_not_just_index_flags(self):
        for kind in ['head', 'dirty', 'content', 'changed_head', 'changed_status', 'valid']:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                tmp_path = Path(directory)
                # Mock only Git observations; byte identity is checked against real fixture files.
                hashes = {}
                tree = []
                for name in web.SOURCES:
                    path = tmp_path / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    raw = b'fixture source'
                    path.write_bytes(raw)
                    hashes[name] = web.digest(raw)
                    oid = web.hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
                    tree.append('100644 blob ' + oid + '\t' + name)
                if kind == 'content':
                    (tmp_path / web.SOURCES[0]).write_bytes(b'changed despite clean status')
                outputs = [str(tmp_path), 'e' * 40 if kind == 'head' else SHA,
                           ' M private-path' if kind == 'dirty' else '',
                           '\0'.join(web.SOURCES) + '\0', '\0'.join(tree) + '\0',
                           'e' * 40 if kind == 'changed_head' else SHA,
                           ' M source' if kind == 'changed_status' else '']
                with patch.object(web, '_command', side_effect=outputs):
                    if kind == 'valid':
                        _, tree_digest, latest, actual = web._checkout_identity(tmp_path, SHA)
                        assert actual == hashes and latest > 0 and len(tree_digest) == 64
                    else:
                        with self.assertRaises(ValueError):
                            web._checkout_identity(tmp_path, SHA)

    def test_release_probe_checks_stale_start_and_served_js(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        from io import BytesIO
        class Response(BytesIO):
            status = 200
        state, config = tmp_path / 'state', tmp_path / 'config'
        state.mkdir(mode=0o700)
        config.write_text('private configuration')
        config.chmod(0o600)
        args = argparse.Namespace(expected_checkout=web.ROOT, expected_state_root=state,
                                  expected_config=config, candidate_sha=SHA,
                                  host_url='http://127.0.0.1:18266', timeout=1)
        sources = {p: web.digest((web.ROOT / p).read_bytes()) for p in web.SOURCES}
        listener = {'pid': 1234, 'started_epoch': 200, 'port': 18266}
        for stale, wrong_js in ((False, False), (True, False), (False, True)):
            with patch.object(web.sys, 'platform', 'darwin'), \
                 patch.object(web, '_checkout_identity', return_value=(web.ROOT, 'f' * 64, 100, sources)), \
                 patch.object(web, '_listener_identity', return_value={**listener, 'started_epoch': 99 if stale else 200}), \
                 patch.object(web, 'build_opener') as opener:
                opener.return_value.open.return_value = Response(b'wrong' if wrong_js else (web.ROOT / web.BUILD_JS).read_bytes())
                if stale or wrong_js:
                    with self.assertRaises(ValueError):
                        web.verify_local_release(args)
                else:
                    identity = web.verify_local_release(args)
                    assert identity['status'] == 'VERIFIED'
                    recorded = json.dumps(identity)
                    assert str(state) not in recorded and str(config) not in recorded
                    assert 'private configuration' not in recorded
                    request = opener.return_value.open.call_args.args[0]
                    assert request.endswith('/web/shared/browser_runtime/port.js')

    def test_build_receipt_must_bind_the_actual_host_port(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = write_fixture(tmp_path)
        doc['environment']['web_host'] = 'http://127.0.0.1:18265'
        assert evaluate(tmp_path, doc)['status'] == 'UNVERIFIED'

    def test_invalid_origin_never_records_credentials_or_reads_cookie(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        args = argparse.Namespace(output_dir=tmp_path / 'run', candidate_sha=SHA,
                                  cookie_file=tmp_path / 'cookie', session_id='test',
                                  host_url='http://user:private-cookie@127.0.0.1:18266')
        with patch.object(web, 'read_private_cookie') as cookie:
            doc = web.run(args)
            cookie.assert_not_called()
        assert doc['status'] == 'UNVERIFIED'
        for path in args.output_dir.iterdir():
            assert 'private-cookie' not in path.read_text()

    def test_preflight_failure_is_unverified_before_private_cookie_use(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        args = argparse.Namespace(output_dir=tmp_path / 'run', candidate_sha=SHA,
                                  cookie_file=tmp_path / 'cookie', session_id='test',
                                  host_url='http://127.0.0.1:18266', verify_local_release=True)
        with patch.object(web, 'verify_local_release', side_effect=ValueError('listener_predates_source')), \
             patch.object(web, 'read_private_cookie') as cookie, patch.object(web, 'HostClient') as client:
            doc = web.run(args)
            cookie.assert_not_called()
            client.assert_not_called()
        assert doc['status'] == 'UNVERIFIED'
        obs = json.loads((args.output_dir / 'observations.json').read_text())
        assert obs['failure'] == 'ValueError:listener_predates_source'

    def test_runner_requires_bracketed_build_checks_around_successful_actions(self):
        for mode in ['verified', 'attached', 'replaced', 'postflight_failure']:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                tmp_path = Path(directory)
                # Explicit fake product transcript to exercise runner state decisions only.
                from unittest.mock import MagicMock
                obs, _ = fixture_observations()
                args = argparse.Namespace(output_dir=tmp_path / 'run', candidate_sha=SHA,
                                          cookie_file=tmp_path / 'cookie', session_id=obs['session_id'],
                                          host_url='http://127.0.0.1:18266', verify_local_release=mode != 'attached',
                                          timeout=1, bind='127.0.0.1', port=0, target_origin='http://test.invalid')
                client = MagicMock()
                client.events = []
                remaining = iter(obs['host_events'])
                projection = web.ObservationProjection()
                def call(*args, **kwargs):
                    event = next(remaining)
                    recorded = {**event, 'request': projection.request(event.get('request'))}
                    if 'response' in event:
                        recorded['response'] = projection.response(event['path'], event['response'])
                    client.events.append(recorded)
                    if event['status'] == 401:
                        raise RuntimeError('host_http_401')
                    return event.get('response')
                client.call.side_effect = call
                target = MagicMock(nonce=obs['challenge'], url=obs['target_url'])
                target.snapshot.return_value = obs['target_events']
                target.loaded.wait.return_value = target.submitted.wait.return_value = True
                target.__enter__.return_value = target
                sources = {p: web.digest((web.ROOT / p).read_bytes()) for p in web.SOURCES}
                before = build_fixture(sources)
                after = dict(before)
                if mode == 'replaced':
                    after['pid'] += 1
                probes = [before, ValueError('served_js_mismatch') if mode == 'postflight_failure' else after]
                with patch.object(web, 'HostClient', return_value=client), \
                     patch.object(web, 'read_private_cookie', return_value='secret-cookie'), \
                     patch.object(web, 'ControlledTarget', return_value=target), \
                     patch.object(web.secrets, 'token_hex', return_value=obs['expected_value']), \
                     patch.object(web, 'verify_local_release', side_effect=probes):
                    doc = web.run(args)
                assert doc.get('product_action_status') == 'PASS'
                assert doc['status'] == ('PASS' if mode == 'verified' else 'UNVERIFIED')
                assert evaluate(args.output_dir, doc)['product_entry_connected']
                assert evaluate(args.output_dir, doc)['status'] == doc['status']
                assert 'secret-cookie' not in json.dumps(doc)
