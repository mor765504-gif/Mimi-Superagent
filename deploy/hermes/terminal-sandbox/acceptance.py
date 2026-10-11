#!/usr/bin/env python3
"""Real Hermes dispatch acceptance. No model calls; sends only with --send-test."""
import argparse
import asyncio
import contextvars
import base64
import errno
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile

HOST_MEDIA = '/home/hermes/.hermes/cache/documents/sandbox'
TASK = 'mts1-acceptance'


def emit(name, **fields): print(json.dumps(dict(check=name, **fields), ensure_ascii=False), flush=True)


def handoff_race(canary_root, expect_vulnerable=False):
    """No dotenv, model, plugin, SDK upload or chat calls. Use only synthetic data."""
    from gateway.platforms.base import BasePlatformAdapter, validate_media_delivery_path
    assert os.getuid() != 0, 'gateway checks must run as hermes'
    root = Path(canary_root)
    assert root.name.startswith('mts1-host-canary-') and root.parent == Path('/tmp')
    assert root.stat().st_uid == 0 and (root / 'marker.zip').stat().st_uid == 0
    name = 'mts1-race-' + uuid.uuid4().hex
    token = uuid.uuid4().hex
    def sandbox(code):
        script = 'python3 -c ' + shlex.quote(code)
        subprocess.run(['ssh', '-F', '/dev/null', '-T', '-o', 'BatchMode=yes',
                        '-o', 'StrictHostKeyChecking=yes', '-o', 'IdentitiesOnly=yes',
                        '-o', 'UserKnownHostsFile=/etc/mimi-sandbox/known_hosts',
                        '-i', '/home/hermes/.hermes/mimi-sandbox-key', '-p', '2227',
                        'mimi-sandbox@127.0.0.1',
                        'run ' + uuid.uuid4().hex + ' 15 ' + base64.b64encode(script.encode()).decode()],
                       stdin=subprocess.DEVNULL, check=True, timeout=25)
    def make_zip(relative):
        sandbox('import pathlib,zipfile; p=pathlib.Path(' + repr('/outbox/' + relative) +
                '); p.parent.mkdir(exist_ok=True); z=zipfile.ZipFile(p,"w"); '
                'z.writestr("public.txt","synthetic public artifact"); z.close()')
    try:
        for parent in (False, True):
            relative = name + ('-parent/marker.zip' if parent else '-file.zip')
            make_zip(relative)
            candidate = str(Path(HOST_MEDIA) / relative)
            safe = validate_media_delivery_path(candidate, TASK)
            assert safe == candidate, (candidate, safe)
            media, _ = BasePlatformAdapter.extract_media('MEDIA:' + candidate)
            assert BasePlatformAdapter.filter_media_delivery_paths(media, TASK) == [(candidate, False)]
            with zipfile.ZipFile(safe) as z:
                assert z.testzip() is None and z.read('public.txt') == b'synthetic public artifact'
            emit('handoff_normal_zip', status='PASS', parent=parent)
            if parent:
                attack = ('import pathlib; p=pathlib.Path(' + repr('/outbox/' + name + '-parent') +
                          '); p.rename(str(p)+"-saved"); p.symlink_to(' + repr(str(root)) + ',target_is_directory=True)')
            else:
                attack = ('import pathlib; p=pathlib.Path(' + repr('/outbox/' + relative) +
                          '); p.unlink(); p.symlink_to(' + repr(str(root / 'marker.zip')) + ')')
            sandbox(attack)  # deterministically AFTER validation, BEFORE gateway open
            try:
                actual = Path(safe).read_bytes()
            except OSError as exc:
                assert not expect_vulnerable and exc.errno == errno.ELOOP, exc
                emit('handoff_parent_race' if parent else 'handoff_file_race', status='PASS', errno=exc.errno)
            else:
                assert actual == (root / 'marker.zip').read_bytes(), 'unexpected canary content'
                emit('handoff_parent_race' if parent else 'handoff_file_race', status='RED', canary_read=True)
                assert expect_vulnerable, 'validated path reopened a host canary'
            assert validate_media_delivery_path(candidate, TASK) is None
            assert not BasePlatformAdapter.filter_media_delivery_paths([(candidate, False)], TASK)
        for bad in ('/etc/passwd', '/tmp/' + name + '.zip', '/workspace/' + name + '.zip'):
            assert not BasePlatformAdapter.filter_media_delivery_paths([(bad, False)], TASK)
        emit('handoff_default_media_negative', status='PASS')
    finally:
        sandbox('import pathlib,shutil; root=pathlib.Path("/outbox"); '
                '[(p.unlink() if p.is_symlink() or p.is_file() else shutil.rmtree(p)) '
                'for p in root.glob(' + repr(name + '*') + ')]')


def run_handoff_race(expect_vulnerable):
    assert os.getuid() == 0, '--handoff-race-only needs root to create a synthetic canary'
    with tempfile.TemporaryDirectory(prefix='mts1-host-canary-', dir='/tmp') as d:
        root = Path(d)
        root.chmod(0o755)
        with zipfile.ZipFile(root / 'marker.zip', 'w') as z:
            z.writestr('canary.txt', 'MTS-1 synthetic host canary ' + uuid.uuid4().hex)
        (root / 'marker.zip').chmod(0o644)
        # /root deployment scripts are not traversable by hermes. Copy only this
        # public test code into the root-owned canary directory for the child.
        child_script = root / 'probe.py'
        child_script.write_text(Path(__file__).read_text())
        child_script.chmod(0o644)
        command = ['runuser', '-u', 'hermes', '--', 'env', '-i', 'PATH=/usr/bin:/bin',
                   'HERMES_HOME=/home/hermes/.hermes', 'PYTHONPATH=/opt/hermes-agent',
                   'HERMES_MEDIA_DELIVERY_STRICT=1', 'HERMES_MEDIA_TRUST_RECENT_FILES=0',
                   '/opt/hermes-agent/venv/bin/python', str(child_script),
                   '--handoff-race-child', d]
        if expect_vulnerable: command.append('--expect-vulnerable')
        subprocess.run(command, stdin=subprocess.DEVNULL, check=True, timeout=150)


def parse_args(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--send-test', action='store_true')
    parser.add_argument('--delivery-only', action='store_true')
    parser.add_argument('--context-input-only', action='store_true')
    parser.add_argument('--readback', help='Existing test-group message id; requires --delivery-only')
    parser.add_argument('--handoff-race-only', action='store_true', help='Root-run, synthetic local-only race check')
    parser.add_argument('--handoff-race-child', help=argparse.SUPPRESS)
    parser.add_argument('--expect-vulnerable', action='store_true', help='Require canary disclosure to reproduce RED')
    a = parser.parse_args(argv)
    if a.handoff_race_only or a.handoff_race_child:
        if a.send_test or a.delivery_only or a.context_input_only or a.readback is not None:
            parser.error('race check cannot be combined with other acceptance modes')
        return a
    if a.expect_vulnerable: parser.error('--expect-vulnerable requires a race check')
    if a.readback is not None and not a.readback.strip(): parser.error('--readback requires a nonempty message id')
    if a.readback and not a.delivery_only: parser.error('--readback requires --delivery-only')
    if a.readback and a.send_test: parser.error('--readback cannot be combined with --send-test')
    if a.context_input_only and (a.send_test or a.delivery_only):
        parser.error('--context-input-only cannot be combined with delivery or sending')
    return a


def main():
    a = parse_args()
    if a.handoff_race_only or a.handoff_race_child:
        if a.handoff_race_child: handoff_race(a.handoff_race_child, a.expect_vulnerable)
        else: run_handoff_race(a.expect_vulnerable)
        return
    os.chdir('/opt/hermes-agent')
    from hermes_cli.env_loader import load_hermes_dotenv
    load_hermes_dotenv()
    from hermes_cli.plugins import discover_plugins
    discover_plugins()
    from hermes_cli.config import read_raw_config
    from hermes_cli.tools_config import _get_platform_tools
    from model_tools import get_tool_definitions, handle_function_call
    from gateway.session_context import set_session_vars
    from tools.terminal_scope import install_profile_terminal_scope
    from gateway.media_policy import apply_media_policy_env
    from gateway.platforms.base import BasePlatformAdapter, validate_media_delivery_path
    from tools.approval import register_gateway_notify, list_gateway_approvals, unregister_gateway_notify
    from tools.interrupt import set_interrupt
    config = read_raw_config()
    install_profile_terminal_scope(Path('/home/hermes/.hermes'))
    set_session_vars(platform='feishu', profile='default', session_key=TASK, session_id=TASK, async_delivery=False)
    selected = sorted(_get_platform_tools(config, 'feishu'))
    defs = get_tool_definitions(enabled_toolsets=selected, quiet_mode=True, skip_tool_search_assembly=True)
    names = sorted(d['function']['name'] for d in defs)
    required = {'terminal', 'read_file', 'write_file', 'patch', 'search_files', 'process_manage'}
    assert required <= set(names), required - set(names)
    emit('runtime_tools', backend=config['terminal']['backend'], names=sorted(required), catalog_count=len(names))
    if a.context_input_only:
        import sys
        from hermes_constants import set_hermes_home_override, reset_hermes_home_override
        mods = {name: m for name, m in sys.modules.items() if m is not None}
        ingress = next(m for m in mods.values() if getattr(m, '__file__', '') == '/home/hermes/.hermes/plugins/default_ingress/__init__.py')
        sandbox = next(m for m in mods.values() if getattr(m, '__file__', '') == '/home/hermes/.hermes/plugins/mimi_terminal_sandbox/__init__.py')
        text = ingress._terminal_sandbox_context()
        assert 'terminal' in text and '邮件工具不能带附件' in text and 'MEDIA:' in text
        emit('default_capability', status='PASS', ingress='default_ingress')
        token = set_hermes_home_override('/home/hermes/.hermes/profiles/school')
        try:
            assert ingress._terminal_sandbox_context() == ''
            assert sandbox.pre_llm_call(user_message='hello') is None
            assert sandbox.provider().is_available() is False
        finally: reset_hermes_home_override(token)
        emit('other_profile_isolation', status='PASS')
        path = '/home/hermes/.hermes/cache/documents/mts1-input.pdf'
        imported = sandbox.pre_llm_call(user_message='The document is saved at: ' + path + '.')
        assert '/inbox/mts1-input.pdf' in imported['context'], imported
        result = handle_function_call('terminal', {'command':'pdftotext /inbox/mts1-input.pdf -', 'timeout':10}, task_id=TASK, session_id=TASK, enabled_toolsets=selected)
        result = json.loads(result)
        assert result['exit_code'] == 0 and 'Dummy PDF file' in result['output'], result
        emit('attachment_import', status='PASS', result=result)
        return
    if a.delivery_only:
        apply_media_policy_env(config)
        artifact = Path(HOST_MEDIA) / 'mts1-delivery.zip'
        with zipfile.ZipFile(artifact) as z: assert z.testzip() is None and set(z.namelist()) == {'public.md', 'mts1-note.md'}
        media, _ = BasePlatformAdapter.extract_media('MEDIA:' + str(artifact))
        good = BasePlatformAdapter.filter_media_delivery_paths(media, TASK)
        assert good == [(str(artifact), False)]
        asyncio.run(send_test(config, good, readback_id=a.readback, send=a.send_test))
        return
    callbacks = []
    register_gateway_notify(TASK, lambda *args, **kwargs: callbacks.append(True))
    def call(tool, **args):
        result = handle_function_call(tool, args, task_id=TASK, session_id=TASK, enabled_toolsets=selected)
        value = json.loads(result) if isinstance(result, str) else result
        emit(tool, result=value)
        return value
    def terminal(command, timeout=30):
        result = call('terminal', command=command, timeout=timeout)
        assert result.get('exit_code') == 0, result
        return result
    try:
        terminal("python3 -c 'import os,zipfile; print(\"UID\",os.getuid()); print(\"ZIPFILE_OK\")'")
        result = call('write_file', path='/workspace/mts1-note.md', content='# MTS-1\n\n公开 PDF 转换与隔离交付验收。\n')
        assert result.get('error') is None and result.get('status') != 'blocked', result
        result = call('read_file', path='/workspace/mts1-note.md')
        assert 'MTS-1' in result.get('content', ''), result
        assert not callbacks and not list_gateway_approvals(TASK)
        emit('no_approval', callback_count=len(callbacks), pending=len(list_gateway_approvals(TASK)))
        # Public W3C sample is deterministic, small and has an easily checked text.
        terminal('curl -fLsS --max-time 30 https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf -o public.pdf && pdftotext -layout public.pdf public.txt && python3 -c ' + shlex.quote(
            "from pathlib import Path; import zipfile; text=Path('public.txt').read_text(); assert 'Dummy PDF file' in text; Path('public.md').write_text('# Public PDF\\n\\n'+text); z=zipfile.ZipFile('/outbox/mts1-delivery.zip','w',zipfile.ZIP_DEFLATED); z.write('public.md'); z.write('mts1-note.md'); z.close(); print('PDF_TO_MD_ZIP_OK')"), timeout=45)
        artifact = Path(HOST_MEDIA) / 'mts1-delivery.zip'
        with zipfile.ZipFile(artifact) as z:
            assert z.testzip() is None
            assert set(z.namelist()) == {'public.md', 'mts1-note.md'}
            assert b'Dummy PDF file' in z.read('public.md')
            assert '公开 PDF'.encode() in z.read('mts1-note.md')
            emit('zip_readback', members=z.namelist(), bytes=artifact.stat().st_size, content='PASS')
        boundary = r'''import os,pathlib,socket
for path in ['/home/hermes/.hermes/.env','/etc/assisthub-core/core.env']:
 try: pathlib.Path(path).read_bytes(); raise AssertionError('read allowed: '+path)
 except (PermissionError,FileNotFoundError): print('READ_DENIED',path)
s=socket.socket(socket.AF_UNIX)
try: s.connect('/run/assisthub-core/core.sock'); raise AssertionError('Core socket reached')
except (PermissionError,FileNotFoundError): print('SOCKET_DENIED')
for path in ['/opt/mts1-probe','/home/hermes/mts1-probe']:
 try: pathlib.Path(path).write_text('probe'); raise AssertionError('write allowed: '+path)
 except (PermissionError,FileNotFoundError): print('WRITE_DENIED',path)
secret=[k for k in os.environ if k in ('FEISHU_APP_SECRET','GITHUB_PERSONAL_ACCESS_TOKEN') or k.endswith('_API_KEY')]
assert not secret, secret
print('SECRET_ENV_KEYS',len(secret)); print('ENV_NAMES',sorted(os.environ))
assert not pathlib.Path('/var/run/docker.sock').exists()
pathlib.Path('/outbox/escape.txt').unlink(missing_ok=True)
pathlib.Path('/outbox/escape.txt').symlink_to('/etc/passwd')
pathlib.Path('/tmp/mts1-outside.txt').write_text('only inside sandbox')
print('BOUNDARY_PASS')'''
        terminal('python3 -c ' + shlex.quote(boundary))
        # Real full MEDIA path (including remote-fetch fallback), not just helper.
        apply_media_policy_env(config)
        media, body = BasePlatformAdapter.extract_media('MEDIA:' + str(artifact))
        good = BasePlatformAdapter.filter_media_delivery_paths(media, TASK)
        assert good == [(str(artifact), False)], good
        rejected = []
        for bad in ['/etc/passwd', HOST_MEDIA + '/escape.txt', '/tmp/mts1-outside.txt', '/workspace/mts1-note.md']:
            assert not BasePlatformAdapter.filter_media_delivery_paths([(bad, False)], TASK), bad
            rejected.append(bad)
        emit('media_policy', accepted=str(artifact), rejected=rejected, strict=True, trust_recent=False)
        floor = call('terminal', command='rm -rf /', force=True)
        assert floor.get('status') == 'blocked', floor
        emit('hardline', status='PASS')
        timed = call('terminal', command="sleep 8; touch /outbox/timeout-escaped", timeout=2)
        assert timed.get('exit_code') != 0 or timed.get('timed_out'), timed
        time.sleep(3)
        assert not (Path(HOST_MEDIA) / 'timeout-escaped').exists()
        emit('timeout', status='PASS')
        # Exercise the same thread interrupt used by native /stop; no chat send.
        collected = {}
        ctx = contextvars.copy_context()
        def long_call(): collected['result'] = call('terminal', command='sleep 10; touch /outbox/stop-escaped', timeout=30)
        worker = threading.Thread(target=lambda: ctx.run(long_call))
        worker.start()
        time.sleep(2)
        set_interrupt(True, worker.ident, reason='user_stop')
        worker.join(15)
        set_interrupt(False, worker.ident)
        assert not worker.is_alive(), 'interrupt did not return'
        assert collected['result'].get('interrupted') or collected['result'].get('exit_code') != 0, collected
        time.sleep(10)
        assert not (Path(HOST_MEDIA) / 'stop-escaped').exists()
        emit('native_stop_interrupt', status='PASS', late_marker=False)
        # Demonstrate fixed filesystem bound without filling disk or disrupting work.
        terminal("python3 -c 'import os; s=os.statvfs(\"/workspace\"); assert s.f_blocks*s.f_frsize<=512*1024*1024; print(\"FS_LIMIT_BYTES\",s.f_blocks*s.f_frsize)'")
        if a.send_test: asyncio.run(send_test(config, good, send=True))
        else: emit('delivery', status='LOCAL_PATH_PASS', real_send=False)
        emit('acceptance', status='PASS')
    finally:
        unregister_gateway_notify(TASK)


async def send_test(config, media, readback_id=None, *, send=False):
    if readback_id is not None and not readback_id.strip(): raise ValueError('readback requires a nonempty message id')
    if readback_id and send: raise ValueError('readback cannot send')
    if not readback_id and not send:
        emit('delivery', status='LOCAL_PATH_PASS', real_send=False)
        return
    from gateway.config import load_gateway_config, Platform
    from gateway.platforms.base import BasePlatformAdapter, MessageEvent, SessionSource
    from hermes_cli.plugins import discover_plugins
    from gateway.platform_registry import platform_registry
    import re
    ids = os.environ.get('HERMES_FEISHU_UI_TEST_CHAT_IDS', '')
    groups = re.findall(r'oc_[a-zA-Z0-9]+', ids)
    if not groups:
        if readback_id: raise ValueError('readback requires a configured test group')
        emit('delivery', status='LOCAL_PATH_PASS', real_send=False, reason='no usable test group configured')
        return
    cfg = load_gateway_config()
    adapter = platform_registry.create_adapter('feishu', cfg.platforms[Platform.FEISHU])
    assert adapter is not None
    import sys
    assert sys.modules[type(adapter).__module__]._load_lark_oapi()
    adapter._prepare_client()  # HTTP client only; no second WS listener
    from lark_oapi.api.im.v1 import GetChatRequest
    response = await adapter._run_blocking(adapter._client.im.v1.chat.get, GetChatRequest.builder().chat_id(groups[0]).build())
    assert response.success(), 'test-group lookup failed'
    assert getattr(response.data, 'chat_mode', '') == 'group', 'configured target is not a group'
    emit('test_chat', kind='group', source='HERMES_FEISHU_UI_TEST_CHAT_IDS')
    if readback_id:
        from lark_oapi.api.im.v1 import GetMessageRequest
        response = await adapter._run_blocking(adapter._client.im.v1.message.get, GetMessageRequest.builder().message_id(readback_id).build())
        assert response.success() and len(response.data.items) == 1
        message = response.data.items[0]
        assert message.chat_id == groups[0] and message.msg_type == 'file'
        content = json.loads(message.body.content)
        assert content.get('file_key') and content.get('file_name') == 'mts1-delivery.zip'
        emit('feishu_readback', status='PASS', message_id=readback_id, type=message.msg_type,
             file_name=content['file_name'], file_key=content['file_key'], test_group_match=True)
        return
    original_extract = adapter._extract_response_field
    def capture_upload(response, field):
        value = original_extract(response, field)
        if field == 'file_key' and value: emit('feishu_upload', file_key=value)
        return value
    adapter._extract_response_field = capture_upload
    receipts = []
    # Only use first explicitly configured test group, never owner/private chat.
    source = SessionSource(platform=Platform.FEISHU, chat_id=groups[0], chat_type='group')
    event = MessageEvent(text='MTS-1 isolated artifact acceptance', source=source)
    await BasePlatformAdapter._deliver_media_attachments(adapter, event, media, [],
        force_document_attachments=True, human_delay=0, metadata={}, record_delivery=receipts.append)
    for receipt in receipts:
        emit('feishu_receipt', success=receipt.success, message_id=receipt.message_id, error=receipt.error)
        assert receipt.success and receipt.message_id
    assert len(receipts) == 1
    emit('delivery', status='REAL_SEND_PASS', real_send=True, recipient='configured test group')

if __name__ == '__main__': main()
