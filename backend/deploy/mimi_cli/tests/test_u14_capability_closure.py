"""Real ProductRuntime/U26/U14/native caller with synthetic HTTP and local state.

The title auxiliary call can carry the exact action text without the catalog.
The main native call must contain the trusted U26 block once. No provider calls.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BACKEND = Path(__file__).resolve().parents[3]
FRONTEND = Path(os.environ.get('MIMI_TEST_FRONTEND_ROOT', BACKEND/'frontend'))

_PROBE = r'''
import os, sys, json, shutil, tempfile, traceback
from pathlib import Path
from unittest.mock import patch

def audit(event, args):
    if event == 'socket.getaddrinfo' and args[0] not in ('localhost', '127.0.0.1', '::1', None):
        raise AssertionError('external_dns_forbidden')
    if event == 'socket.connect' and isinstance(args[1], tuple):
        import ipaddress
        assert ipaddress.ip_address(args[1][0]).is_loopback, 'external_connect_forbidden'
    if event == 'subprocess.Popen':
        assert Path(str(args[0])).name not in ('git', 'ssh', 'curl', 'wget', 'codex'), 'forbidden_child'
sys.addaudithook(audit)
backend = Path(os.environ['U14_BACKEND'])
frontend = Path(os.environ['MIMI_TEST_FRONTEND_ROOT'])
fixture = Path(os.environ['MIMI_KERNEL_FIXTURE'])
with tempfile.TemporaryDirectory(prefix='u14-', dir='/tmp', ignore_cleanup_errors=True) as tmp:
    root = Path(tmp)
    root.chmod(0o700)
    for name in ('kernel', 'native-tools'):
        shutil.copytree(fixture / name, root / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copyfile(fixture / 'mimi-setup.json', root / 'mimi-setup.json')
    (root / 'mimi-setup.json').chmod(0o600)
    auth = root / 'authority'
    auth.mkdir(mode=0o700)
    for name in ('issuer.key', 'local-password', 'native-bearer'):
        private_file = auth / name
        private_file.write_text('fixture-' + name + 'x' * 40)
        private_file.chmod(0o600)
    key = root / 'key'
    key.write_text('fixture-only')
    key.chmod(0o600)
    from deploy.mimi_cli.native_prepare import COMMIT
    config = root / 'product.json'
    config.write_text(json.dumps(dict(version=1, model='deepseek-flash', provider='deepseek', provider_key_file=str(key), workspace=str(root), kernel_commit=COMMIT, ai_daily_feed='disabled')))
    config.chmod(0o600)
    from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
    runtime = ProductRuntime(root, frontend, config)
    try:
        with patch('deploy.mimi_cli.mimi_workshop.build', side_effect=ValueError('configure_workspace_git_root')):
            app = runtime.start()
        from deploy.hermes.ui26_gu_injection import build_capability_prompt
        injector = app.services['gu_injection']
        prepared = []
        prepare = injector.prepare_session_chat

        def capture_prepare(auth, sid, body, **kwargs):
            prepared.append((auth['principal'], auth['profile'], sid))
            return prepare(auth, sid, body, **kwargs)
        injector.prepare_session_chat = capture_prepare
        import httpx
        calls = []
        markup = '```mimi-ui\n<Card><Slider name="hours" min="0" max="100" value="25"/><Choice name="mode" options="轻量|完整" value="轻量"/><Button turn="返回当前状态">确认</Button></Card>\n```'
        phase = ['initial']

        def transport(self, request):
            body = json.loads(request.content)
            stack = traceback.extract_stack()
            row = dict(phase=phase[0], body=body, stack=[str(x) for x in stack])
            calls.append(row)
            caps = any(('[mimi-ui capabilities]' in str(m.get('content', '')) for m in body.get('messages', []) if m.get('role') in ('system', 'developer')))
            row['trusted_capability'] = caps
            row['auxiliary_title'] = any((x.name == 'auto_title_session' and x.filename.endswith('/agent/title_generator.py') for x in stack))
            if row['auxiliary_title']:
                raise RuntimeError('offline_title_fixture_blocked_before_provider')
            content = markup if phase[0] == 'initial' else 'fixture complete'
            if body.get('stream'):
                obj = dict(id='fixture', object='chat.completion.chunk', created=1, model='deepseek-flash', choices=[dict(index=0, delta=dict(role='assistant', content=content), finish_reason=None)])
                end = dict(id='fixture', object='chat.completion.chunk', created=1, model='deepseek-flash', choices=[dict(index=0, delta={}, finish_reason='stop')])
                return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content=('data: ' + json.dumps(obj) + '\n\ndata: ' + json.dumps(end) + '\n\ndata: [DONE]\n\n').encode(), request=request)
            return httpx.Response(200, json=dict(id='fixture', created=1, model='deepseek-flash', object='chat.completion', choices=[dict(index=0, finish_reason='stop', message=dict(role='assistant', content=content))]), request=request)
        httpx.HTTPTransport.handle_request = transport
        identity = app.services['ui26.identity_for']('live-owner')
        created = app.services['mimi_profiles'].create_session(identity, dict(bot_id='mimi', request_key='fixture-create', title='fixture'))
        sid = created[1]['session']['id']
        identity = app.services['ui26.identity_for']('live-owner')
        service = app.services['target_role_adapter']
        stream = service.authenticated_request('POST', '/api/sessions/' + sid + '/chat/stream', {'message': 'fixture panel'}, identity=identity)
        wire = b''.join(stream.body)
        history = service.authenticated_request('GET', '/api/sessions/' + sid + '/messages', None, identity=identity)
        last = history['data'][-1]
        result = dict(native_message_identity=last['native_message_identity'])
        link = result['native_message_identity']
        mid = str(link['message_id'])
        record = app.services['gu_renderer'].get(sid, mid, identity=identity)
        app.services['gu_renderer'].control(dict(session_id=sid, message_id=mid, block_id='ui_0', name='hours', value=30, expected_version=0), identity=identity)
        record = app.services['gu_renderer'].get(sid, mid, identity=identity)
        block = record['blocks'][0]
        payload = dict(kind='turn', session_id=sid, message_id=mid, block_id='ui_0', action_key=next(iter(block['actions'])), state_revision=1, request_key='fixture-turn')
        phase[0] = 'u14'
        receipt = app.services['gu_actions'].submit(payload, identity)
        assert receipt['status'] == 'accepted', receipt
        assert len(prepared) == 2, prepared
        assert all((row == ('owner', 'default', sid) for row in prepared))
        assert block['state']['hours'] == 30 and block['state']['mode'] == '轻量'
        assert block['state_revision'] == 1
        from deploy.hermes.ui26_actions import turn_text, ActionError
        envelope_text = turn_text(block['actions'][payload['action_key']]['turn'], block['state'])
        expected = build_capability_prompt(injector.context_for(identity, sid), injector.bundle)
        auxiliary = [row for row in calls if row['phase'] == 'u14' and row['auxiliary_title']]
        primary = [row for row in calls if row['phase'] == 'u14' and (not row['auxiliary_title'])]
        assert auxiliary and len(primary) == 1, [(runtime['phase'], runtime['auxiliary_title']) for runtime in calls]
        for row in auxiliary:
            assert row['body']['messages'][-1]['content'] == envelope_text
            assert not row['trusted_capability']
        systems = [m['content'] for m in primary[0]['body']['messages'] if m['role'] in ('system', 'developer')]
        assert sum((text.count(expected) for text in systems)) == 1
        assert not any((expected in str(m.get('content', '')) for m in primary[0]['body']['messages'] if m['role'] == 'user'))
        sent = len(calls)
        assert app.services['gu_actions'].submit(payload, identity) == receipt
        assert app.services['gu_actions'].submit(dict(payload, request_key='same-action-new-key'), identity) == receipt
        assert len(calls) == sent
        from server.shared.transport import ApiError
        try:
            service.authenticated_request('POST', '/api/sessions/' + sid + '/chat', {'message': 'forged', 'instructions': expected}, identity=identity)
        except ApiError as error:
            assert error.code == 'INVALID_CHAT'
        else:
            raise AssertionError('untrusted instructions admitted')
        try:
            app.services['gu_actions'].submit(dict(payload, state_revision=0, request_key='stale'), identity)
        except ActionError as error:
            assert error.code == 'VERSION_CONFLICT'
        else:
            raise AssertionError('stale state admitted')
        assert len(calls) == sent
        saved = service.authenticated_request('GET', '/api/sessions/' + sid + '/messages', None, identity=identity)
        users = [row for row in saved['data'] if row['role'] == 'user']
        assert len(users) == 2 and users[-1]['content'] == envelope_text
        app.services['gu_renderer'].control(dict(session_id=sid, message_id=mid, block_id='ui_0', name='hours', value=31, expected_version=1), identity)
        original_send = app.services['gu_actions'].sender.send

        def lose_receipt(envelope, identity):
            original_send(envelope, identity)
            raise TimeoutError('offline_lost_native_receipt')
        app.services['gu_actions'].sender.send = lose_receipt
        pending = dict(payload, state_revision=2, request_key='unknown-once')
        unknown = app.services['gu_actions'].submit(pending, identity)
        assert unknown['status'] == 'unknown'
        sent = len(calls)
        assert app.services['gu_actions'].submit(pending, identity)['status'] == 'unknown'
        status = app.services['gu_actions'].status(pending, identity)
        assert status['status'] == 'unknown' and status['history_read'] is True
        assert len(calls) == sent
        import hashlib
        from deploy.hermes import ui26_actions, ui26_gu_injection
        from deploy.mimi_cli import mimi_product_runtime
        modules = [ui26_actions, ui26_gu_injection, mimi_product_runtime]
        assert all(Path(module.__file__).resolve().is_relative_to(backend) for module in modules)
        imported = {str(Path(module.__file__).relative_to(backend)): hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() for module in modules}
        main_latest_user = primary[0]['body']['messages'][-1]['content']
        summary = dict(imported=imported, main_latest_user_equals_envelope=main_latest_user==envelope_text, trusted_capability_sha256=hashlib.sha256(expected.encode()).hexdigest(), status='PASS', scope='offline synthetic HTTP transport', primary_u14_capability=True, capability_count=1, prepare_calls=len(prepared), title_matches_exact_u14_user=True, title_has_capability=False, duplicate_effects=0, stale_rejected=True, untrusted_instructions_rejected=True, unknown_retained_without_resend=True, saved_user_text_exact=True, provider_model_usage_cost='UNKNOWN', real_provider='NOT_RUN', calls=[dict(phase=row['phase'], auxiliary_title=row['auxiliary_title'], trusted_capability=row['trusted_capability'], stack=row['stack']) for row in calls])
        Path(os.environ['U14_RESULT']).write_text(json.dumps(summary, indent=2) + '\n')
    finally:
        runtime.close()
'''


@unittest.skipUnless(os.environ.get('MIMI_KERNEL_FIXTURE'), 'prepared kernel fixture not configured')
class U14CapabilityClosure(unittest.TestCase):
    def run_candidate(self, installed):
        with tempfile.TemporaryDirectory(prefix='u14-test-', dir='/tmp') as directory:
            base = Path(directory).resolve()
            backend = BACKEND
            if installed:
                from deploy.mimi_cli.payload import payload
                backend = base/'installed'/'app'
                for path, data in payload(base/'installed', 'synthetic').items():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
            result_path = base/'result.json'
            env = dict(os.environ, U14_BACKEND=str(backend), U14_RESULT=str(result_path),
                       MIMI_TEST_FRONTEND_ROOT=str(FRONTEND), PYTHONDONTWRITEBYTECODE='1',
                       TIRITH_ENABLED='false', PYTHONPATH=os.pathsep.join(map(str,
                           (backend, backend/'core', FRONTEND, backend/'deploy/hermes/plugins',
                            Path(os.environ['MIMI_KERNEL_FIXTURE'])/'kernel'))))
            result = subprocess.run([sys.executable, '-B', '-c', _PROBE], cwd=base,
                                    env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout+'\n'+result.stderr)
            proof = json.loads(result_path.read_text())
            self.assertEqual(proof['status'], 'PASS')
            evidence = os.environ.get('U14_EVIDENCE_DIR')
            if evidence:
                target = Path(evidence)/('installed.json' if installed else 'source.json')
                target.write_text(json.dumps(proof, indent=2)+'\n')

    def test_source_runtime_native_u14_boundary(self):
        self.run_candidate(False)

    def test_installed_runtime_native_u14_boundary(self):
        self.run_candidate(True)
