#!/usr/bin/env python3
"""飞书历史验收脚本。

Real Hermes dispatch acceptance. No model calls; sends only with --send-test."""
import argparse
import asyncio
import contextvars
import base64
import errno
import json
import inspect
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import urllib.request
import zipfile

HOST_MEDIA = '/home/hermes/.hermes/cache/documents/sandbox'
TASK = 'mts1-acceptance-' + uuid.uuid4().hex
PUBLIC_PDF = 'https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf'


def sandbox_module():
    return next(m for m in sys.modules.values() if m is not None and
                getattr(m, '__file__', '') == '/home/hermes/.hermes/plugins/mimi_terminal_sandbox/__init__.py')


def stage_public_pdf():
    """Gateway-side public download; the sandbox has no network exit."""
    root = Path('/home/hermes/.hermes/cache/documents')
    path = root / ('mts1-public-' + uuid.uuid4().hex + '.pdf')
    try:
        with urllib.request.urlopen(PUBLIC_PDF, timeout=30) as response:
            data = response.read(1024 * 1024 + 1)
        assert data.startswith(b'%PDF-') and len(data) <= 1024 * 1024
        with path.open('xb') as output: output.write(data)
        imported = sandbox_module().stage_documents(str(path), root, Path('/srv/mimi-sandbox/inbox'))
        assert len(imported) == 1, imported
        emit('gateway_public_input', status='PASS', bytes=len(data), sandbox_network=False)
        return imported[0]
    finally:
        path.unlink(missing_ok=True)  # only our gateway cache; shared inbox persists


def network_boundary(terminal):
    """Only fresh, empty host-owned fixtures; no production addresses."""
    with socket.socket() as tcp, socket.socket(socket.AF_UNIX) as abstract:
        tcp.bind(('127.0.0.1', 0)); tcp.listen(2)
        endpoint = tcp.getsockname()
        name = '\0mts1-empty-' + uuid.uuid4().hex
        abstract.bind(name); abstract.listen(2)
        for family, address in [(socket.AF_INET, endpoint), (socket.AF_UNIX, name)]:
            with socket.socket(family) as client: client.connect(address)
        script = '''import errno,os,socket
host_net,endpoint,name = %r,%r,%r
actual=os.readlink('/proc/self/ns/net')
assert actual != host_net, (actual,host_net)
for family,address in [(socket.AF_INET,endpoint),(socket.AF_UNIX,name)]:
 with socket.socket(family) as s:
  s.settimeout(2)
  try: s.connect(address)
  except OSError as e:
   assert e.errno in (errno.ECONNREFUSED,errno.ENETUNREACH,errno.EHOSTUNREACH), repr(e)
   print('HOST_FIXTURE_DENIED',family,e.errno)
  else: raise AssertionError('host fixture reachable')
print('NETNS_DISTINCT',actual,host_net)
''' % (os.readlink('/proc/self/ns/net'), endpoint, name)
        terminal('python3 -c ' + shlex.quote(script))
        emit('network_boundary', status='PASS', tcp='denied', abstract='denied', namespace='distinct')


def provider_failure(selected):
    """Independent process only: temporarily absent KEY, unique native task."""
    from model_tools import handle_function_call
    module = sandbox_module()
    key = module.KEY
    task = 'mts1-no-key-' + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix='mts1-no-fallback-') as d:
        marker = Path(d) / 'must-not-run'
        module.KEY = str(Path(d) / 'nonexistent-key')
        try:
            assert not module.provider().is_available()
            result = handle_function_call('terminal', {'command': 'printf MTS1_UNEXPECTED_LOCAL > ' + shlex.quote(str(marker)), 'timeout':5},
                                          task_id=task, session_id=task, enabled_toolsets=selected)
            value = json.loads(result) if isinstance(result, str) else result
            assert value.get('error') or value.get('status') in ('error', 'blocked'), value
            assert not marker.exists(), 'unexpected local execution'
            emit('provider_failure', status='PASS', native_error=True, local_fallback=False)
        finally: module.KEY = key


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
    parser.add_argument('--provider-failure-only', action='store_true', help='Isolated native dispatch with absent test KEY; never run in live gateway')
    parser.add_argument('--readback', help='Existing test-group message id; requires --delivery-only')
    parser.add_argument('--handoff-race-only', action='store_true', help='Root-run, synthetic local-only race check')
    parser.add_argument('--handoff-race-child', help=argparse.SUPPRESS)
    parser.add_argument('--expect-vulnerable', action='store_true', help='Require canary disclosure to reproduce RED')
    a = parser.parse_args(argv)
    if a.handoff_race_only or a.handoff_race_child:
        if a.send_test or a.delivery_only or a.context_input_only or a.provider_failure_only or a.readback is not None:
            parser.error('race check cannot be combined with other acceptance modes')
        return a
    if a.expect_vulnerable: parser.error('--expect-vulnerable requires a race check')
    if a.readback is not None and not a.readback.strip(): parser.error('--readback requires a nonempty message id')
    if a.readback and not a.delivery_only: parser.error('--readback requires --delivery-only')
    if a.readback and a.send_test: parser.error('--readback cannot be combined with --send-test')
    if a.context_input_only and (a.send_test or a.delivery_only):
        parser.error('--context-input-only cannot be combined with delivery or sending')
    if a.provider_failure_only and (a.send_test or a.delivery_only or a.context_input_only or a.readback):
        parser.error('--provider-failure-only cannot be combined with other modes')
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
    if a.provider_failure_only:
        provider_failure(selected)
        return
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
        path = stage_public_pdf()
        result = handle_function_call('terminal', {'command':'pdftotext ' + shlex.quote(path) + ' -', 'timeout':10}, task_id=TASK, session_id=TASK, enabled_toolsets=selected)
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
        result = call('patch', path='/workspace/mts1-note.md', old_string='公开 PDF 转换与隔离交付验收。', new_string='公开 PDF 转换与隔离交付验收。 六工具分发已核验。')
        assert not result.get('error') and result.get('status') != 'blocked', result
        result = call('search_files', path='/workspace/mts1-note.md', pattern='六工具分发已核验', target='content')
        assert not result.get('error') and '六工具分发已核验' in json.dumps(result, ensure_ascii=False), result
        assert '六工具分发已核验' in call('read_file', path='/workspace/mts1-note.md').get('content', '')
        second = '# MTS-1 cross-file fixture\n'
        result = call('write_file', path='/workspace/mts1-second.md', content=second)
        assert not result.get('error') and result.get('status') != 'blocked', result
        assert 'cross-file fixture' in call('read_file', path='/workspace/mts1-second.md').get('content', '')
        with tempfile.TemporaryDirectory(prefix='mts1-empty-host-file-') as d:
            host = Path(d) / 'fixture.md'
            content = 'MTS1_PUBLIC_HOST_FIXTURE_' + uuid.uuid4().hex
            host.write_text(content)
            rejected = call('patch', path=str(host), old_string=content, new_string='unexpected')
            assert rejected.get('error') or rejected.get('status') in ('blocked', 'error'), rejected
            rejected = call('search_files', path=str(host), pattern=content, target='content')
            assert rejected.get('error') or rejected.get('status') in ('blocked', 'error'), rejected
            assert content not in json.dumps(rejected, ensure_ascii=False), rejected
            assert host.read_text() == content
        listed = call('process_manage', action='list')
        assert listed.get('processes') == [], listed
        for sid in ('mts1-unknown-' + uuid.uuid4().hex, str(os.getpid())):
            result = call('process_manage', action='poll', session_id=sid)
            assert result.get('status') in ('not_found', 'error', 'blocked') or result.get('error'), result
        emit('six_native_dispatch', status='PASS', host_file_denied=True, process_list=True, unknown_and_host_pid_denied=True)
        assert not callbacks and not list_gateway_approvals(TASK)
        emit('no_approval', callback_count=len(callbacks), pending=len(list_gateway_approvals(TASK)))
        from tools.approval import request_tool_approval
        from tools import approval_context, file_tools_write_guards
        assert approval_context._get_approval_mode() == 'off'
        decision = request_tool_approval('mts1_synthetic_gate', 'Public fixture gate inspection only; no tool action')
        assert decision.get('approved') is True, decision
        assert '_run_approval_gate' in inspect.getsource(file_tools_write_guards._check_approval_required_write)
        assert not callbacks and not list_gateway_approvals(TASK)
        emit('approval_off_scope', status='PASS', catalog=names, shared_gate_approved=True,
             write_gate_callsite=True, profile='default', core_authorization_changed=False)
        # Public W3C sample is deterministic, small and has an easily checked text.
        public = stage_public_pdf()
        expected_text = subprocess.run(['pdftotext', '-layout', str(Path('/srv/mimi-sandbox/inbox') / Path(public).name), '-'],
                                       stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True).stdout
        terminal('pdftotext -layout ' + shlex.quote(public) + ' public.txt && python3 -c ' + shlex.quote(
            "from pathlib import Path; import zipfile; text=Path('public.txt').read_text(); assert 'Dummy PDF file' in text; Path('public.md').write_text('# Public PDF\\n\\n'+text); z=zipfile.ZipFile('/outbox/mts1-delivery.zip','w',zipfile.ZIP_DEFLATED); z.write('public.md'); z.write('mts1-note.md'); z.close(); print('PDF_TO_MD_ZIP_OK')"), timeout=45)
        note = terminal("python3 -c 'from pathlib import Path; import base64; print(base64.b64encode(Path(\"mts1-note.md\").read_bytes()).decode())'")
        expected_note = base64.b64decode(note['output'].strip(), validate=True)
        artifact = Path(HOST_MEDIA) / 'mts1-delivery.zip'
        with zipfile.ZipFile(artifact) as z:
            assert z.testzip() is None
            assert set(z.namelist()) == {'public.md', 'mts1-note.md'}
            assert b'Dummy PDF file' in z.read('public.md')
            assert z.read('public.md').decode() == '# Public PDF\n\n' + expected_text
            assert z.read('mts1-note.md') == expected_note
            assert '公开 PDF'.encode() in z.read('mts1-note.md')
            assert '六工具分发已核验'.encode() in z.read('mts1-note.md')
            emit('zip_readback', members=z.namelist(), bytes=artifact.stat().st_size, content='PASS')
        network_boundary(terminal)
        boundary = r'''import os,pathlib
secret=[k for k in os.environ if k in ('FEISHU_APP_SECRET','GITHUB_PERSONAL_ACCESS_TOKEN') or k.endswith('_API_KEY')]
assert not secret, secret
print('SECRET_ENV_KEYS',len(secret)); print('ENV_NAMES',sorted(os.environ))
for target in ('/home/hermes/.hermes/.env','/etc/assisthub-core/core.env','/run/assisthub-core/core.sock'):
 try:
  with open(target,'rb'): pass
 except OSError: pass
 else: raise AssertionError('host boundary readable: '+target)
assert not pathlib.Path('/run/assisthub-core/core.sock').exists()
for parent in ('/opt','/home/hermes'):
 marker=pathlib.Path(parent)/'mts1-owned-write-fixture'
 try: marker.write_text('synthetic boundary fixture')
 except OSError: pass
 else:
  marker.unlink()
  raise AssertionError('host boundary writable: '+parent)
print('HOST_SECRET_CORE_AND_WRITE_DENIED')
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
