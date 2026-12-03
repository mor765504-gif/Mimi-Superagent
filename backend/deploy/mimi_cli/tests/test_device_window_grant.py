"""Unit regressions only: injected identity/driver; no real Mac operations."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

from deploy.mimi_cli.desktop_window_grant import DesktopWindowGrant
from deploy.mimi_cli import native_gui_runtime as gui
from deploy.mimi_cli.tests import test_mobile_desktop_target as existing


@pytest.fixture
def lane(tmp_path):
    base = existing.DesktopTargetTests()
    base.setUp()
    path = tmp_path / 'grant.json'
    g = dict(version=1, grant_id='local-test', principal='owner', profile='default',
        session_id='s', pid=123, window_id=456, title='Isolated test.txt',
        process_started_at='123456.000123', issued_at=100, expires_at=200,
        revoked=False, driver_cmd='/installed/cua-driver', driver_socket=None, driver_embedded=False)
    def save():
        path.write_text(json.dumps(g))
        path.chmod(0o600)
    save()
    observed = {k: g[k] for k in ('pid', 'window_id', 'title', 'process_started_at')}
    observed['app'] = 'TextEdit'
    now = [150]
    calls = []
    def reader(pid, wid):
        calls.append((pid, wid))
        return deepcopy(observed)
    authority = DesktopWindowGrant(path, scope=('owner', 'default'), workspace=tmp_path,
        window_reader=reader, clock=lambda: now[0], readiness=lambda env: dict(ready=True))
    base.app.services['desktop_window_grant'] = authority
    base.app.services['mimi_environment'] = authority
    base.policy = {}
    def select():
        target = base.service.targets(base.auth, 's')['targets'][0]['id']
        base.service.select(base.auth, 's', target, credential_check=lambda: None)
    return SimpleNamespace(base=base, path=path, grant=g, save=save, authority=authority,
        observed=observed, now=now, calls=calls, select=select)


def test_explicit_owner_file_resolves_only_bound_session(lane):
    x = lane
    assert x.authority.resolve('other') is None
    assert x.authority.readback(dict(x.base.auth, principal='other'), 's')['code'] == 'WINDOW_GRANT_SCOPE_DENIED'
    env = x.authority.resolve('s')
    assert isinstance(env, gui.EnvironmentIdentity)
    assert env.driver_cmd == '/installed/cua-driver'
    assert gui.EnvironmentIdentity.from_mapping(env.to_dict()) == env
    assert x.base.service.targets(x.base.auth, 's')['selected_id'] is None
    with x.base.bound() as ctx: assert ctx is None
    x.select()
    assert set(x.calls) == {(123, 456)}


def test_native_plugin_arguments_pin_target_and_deny_escalation(lane):
    x = lane
    x.select()
    with x.base.bound() as ctx:
        for action in ('capture', 'observe'):
            assert ctx.runtime.execute(action, {'action': action, 'mode': 'vision'})['ok']
            args = x.base.runtime.execute.call_args.args[1]
            assert (args['pid'], args['window_id'], args['app']) == (123, 456, 'TextEdit')
            assert args['expected_window_title'] == x.grant['title']
        x.base.runtime.execute.reset_mock()
        for action, args in [('type', {}), ('list_windows', {}), ('launch_app', {}),
                ('capture', {'app': 'screen'}), ('capture', {'window_id': 999}),
                ('observe', {'refresh': False}), ('capture', {'driver_cmd': '/bad'}),
                ('capture', {'bring_to_front': True})]:
            assert not ctx.runtime.execute(action, args)['ok']
        assert not ctx.runtime.execute('capture', {}, session_id='other')['ok']
        x.base.runtime.execute.assert_not_called()


@pytest.mark.parametrize('action', ['capture', 'observe'])
@pytest.mark.parametrize('selectors', [
    {}, {'app': 'TextEdit'}, {'pid': 123}, {'window_id': 456},
    {'app': 'TextEdit', 'pid': 123, 'window_id': 456},
])
def test_redundant_selectors_use_canonical_host_target(lane, action, selectors):
    lane.select()
    supplied = dict(selectors, action=action, mode='vision', max_elements=12)
    original = deepcopy(supplied)
    with lane.base.bound() as ctx:
        assert ctx.runtime.execute(action, supplied)['ok']
        args = lane.base.runtime.execute.call_args.args[1]
        assert args['app'] == 'TextEdit' and args['pid'] == 123 and args['window_id'] == 456
        assert args['expected_window_title'] == lane.grant['title']
        assert args['mode'] == 'vision' and args['max_elements'] == 12
        if action == 'observe':
            assert args['refresh'] is True
        assert lane.base.runtime.execute.call_args.kwargs['environment'] is ctx.environment
    assert supplied == original


@pytest.mark.parametrize('action', ['capture', 'observe'])
@pytest.mark.parametrize('selectors', [
    {'app': 'Notes'}, {'app': 'com.apple.TextEdit'}, {'pid': 124}, {'window_id': 457},
    {'pid': '123'}, {'window_id': 456.0}, {'pid': True}, {'app': None},
])
def test_redundant_selector_mismatch_never_reaches_driver(lane, action, selectors):
    lane.select()
    with lane.base.bound() as ctx:
        result = ctx.runtime.execute(action, selectors)
        assert result['code'] == 'WINDOW_GRANT_SCOPE_DENIED'
    lane.base.runtime.execute.assert_not_called()


def test_read_proxy_rejects_different_environment(lane):
    from dataclasses import replace
    lane.select()
    with lane.base.bound() as ctx:
        other = replace(ctx.environment, environment_id='another-environment')
        assert ctx.runtime.execute('capture', {}, environment=other)['code'] == 'WINDOW_GRANT_SCOPE_DENIED'
        assert ctx.runtime.execute('capture', {'environment_id': ctx.environment.environment_id})['ok'] is False
    lane.base.runtime.execute.assert_not_called()


@pytest.mark.parametrize('action', ['capture', 'observe'])
@pytest.mark.parametrize('response', ['image', 'ax', 'failure', 'exception'])
def test_window_plugin_response_keeps_content_without_host_diagnostics(lane, action, response):
    from deploy.hermes.plugins.mimi_desktop_gui import handle_desktop_gui
    lane.select()
    private_path = '/private/test-host/driver.sock'
    if response == 'exception':
        lane.base.runtime.execute.side_effect = OSError(private_path)
    elif response == 'failure':
        lane.base.runtime.execute.return_value = dict(ok=False, error=private_path,
            code=private_path, binding={'driver_socket': private_path})
    else:
        result = dict(ok=True, elements=[{'index': 1, 'text': 'Benign document'}],
            screenshot_path=private_path, binding={'workspace_root': private_path},
            last_verdict={'error': private_path}, message=private_path)
        if response == 'image':
            result.update(png_b64='fixture-only', image_mime_type='image/png', artifact_id='guishot:test')
        lane.base.runtime.execute.return_value = result
    with lane.base.bound():
        result = handle_desktop_gui(dict(action=action, app='TextEdit', pid=123, window_id=456))
    encoded = json.dumps(result)
    assert private_path not in encoded
    assert 'screenshot_path' not in encoded and 'binding' not in encoded
    if response == 'image':
        assert result['_multimodal'] is True
        assert result['content'][1]['image_url']['url'] == 'data:image/png;base64,fixture-only'
        assert 'Benign document' in result['text_summary']
    else:
        payload = json.loads(result)
        assert payload['ok'] is (response == 'ax')
        if response == 'ax':
            assert payload['elements'][0]['text'] == 'Benign document'
        else:
            assert payload['code'] == 'WINDOW_CAPTURE_UNAVAILABLE'


@pytest.mark.parametrize('change', ['revoke', 'delete', 'expire', 'title', 'pid-birth', 'replace', 'unsafe'])
def test_revalidation_revokes_live_proxy_without_driver_calls(lane, change):
    x = lane
    x.select()
    with x.base.bound() as ctx:
        if change == 'revoke': x.grant['revoked'] = True; x.save()
        if change == 'delete': x.path.unlink()
        if change == 'expire': x.now[0] = 200
        if change == 'title': x.observed['title'] = 'different'
        if change == 'pid-birth': x.observed['process_started_at'] = 'new-process'
        if change == 'replace': x.grant['grant_id'] = 'replacement'; x.save()
        if change == 'unsafe': x.path.chmod(0o644)
        assert not ctx.runtime.execute('capture', {})['ok']
        x.base.runtime.execute.assert_not_called()
    assert x.base.service.targets(x.base.auth, 's')['selected_id'] is None


@pytest.mark.parametrize('field,value', [('expires_at', float('nan')), ('expires_at', 1001),
    ('issued_at', 151), ('pid', True), ('window_id', 0), ('revoked', 0),
    ('driver_embedded', True), ('driver_cmd', 'relative')])
def test_malformed_or_unbounded_grant_is_typed_unavailable(lane, field, value):
    lane.grant[field] = value
    lane.save()
    result = lane.authority.readback(lane.base.auth, 's')
    assert result['available'] is False and result['code'].startswith('WINDOW_')
    assert lane.base.service.targets(lane.base.auth, 's')['targets'] == []


def test_private_file_symlink_and_missing_configuration_fail_closed(lane):
    real = lane.path.with_suffix('.real')
    lane.path.rename(real)
    lane.path.symlink_to(real)
    assert not lane.authority.readback(lane.base.auth, 's')['available']
    empty = DesktopWindowGrant(None, scope=('owner', 'default'), workspace='/tmp')
    assert empty.resolve('s') is None
    assert empty.readback(lane.base.auth, 's')['code'] == 'WINDOW_GRANT_NOT_CONFIGURED'


def test_standard_installed_embedded_socket_command_does_not_manage_daemon():
    transport = gui.CuaDriverStdioTransport('/installed/signed-driver', driver_session_id='test',
        socket_path='/private/host.sock', embedded=True, permission_mode='standard', no_overlay=False)
    assert transport._daemon is None
    assert transport._build_mcp_command({'mcp_args': ['mcp']}) == [
        '/installed/signed-driver', 'mcp', '--embedded', '--socket', '/private/host.sock']
    with pytest.raises(ValueError):
        gui.CuaDriverStdioTransport('/installed/driver', driver_session_id='test', embedded=True)


@pytest.mark.parametrize('permissions,failed,ready', [
    (dict(accessibility=True, screen_recording=True), False, True),
    (dict(accessibility=False, screen_recording=True), False, False),
    (dict(accessibility=True), False, False),
    (dict(accessibility=True, screen_recording=True, screen_recording_capturable=False), False, False),
    (dict(accessibility=True, screen_recording=True), True, False),
    (None, False, False),
])
def test_doctor_checks_exact_bound_socket_permissions(monkeypatch, permissions, failed, ready):
    from unittest.mock import Mock
    monkeypatch.setattr(gui.sys, 'platform', 'darwin')
    monkeypatch.setattr(gui, 'probe_cua_driver_contract', lambda *a, **kw: dict(
        binary='/installed/signed-driver', version='0.28.2', ready=True, reason=None))
    standalone = Mock(side_effect=AssertionError('standalone status must not run'))
    monkeypatch.setattr(gui, '_run_driver_cli', standalone)
    transport = Mock()
    transport.call_tool.return_value = dict(structuredContent=permissions, isError=failed)
    factory = Mock(return_value=transport)
    monkeypatch.setattr(gui, 'CuaDriverStdioTransport', factory)
    env = dict(environment_id='host', node_id='node:local', session_id='s',
        lease_id='lease', kind='host', provider='macos-host', os='darwin',
        lifecycle_state='ready', capabilities=['gui'], driver_cmd='/installed/signed-driver',
        driver_socket='/private/host.sock', driver_embedded=True)
    result = gui.NativeGuiRuntime().doctor(environment=env)
    assert result['ready'] is ready and result['ok'] is ready
    assert result['can_grant'] is False
    assert '/private/host.sock' not in json.dumps(result)
    assert factory.call_args.args == ('/installed/signed-driver',)
    assert factory.call_args.kwargs['socket_path'] == '/private/host.sock'
    assert factory.call_args.kwargs['embedded'] is True
    assert factory.call_args.kwargs['permission_mode'] == 'standard'
    transport.call_tool.assert_called_once_with('check_permissions', {}, inject_session=False, timeout=10.0)
    transport.stop.assert_called_once()
    standalone.assert_not_called()


def test_bound_permissions_exception_is_closed_and_private(monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(gui, 'probe_cua_driver_contract', lambda *a, **kw: dict(
        binary='/installed/driver', version='0.28.2', ready=True, reason=None))
    transport = Mock()
    transport.call_tool.side_effect = OSError('/private/host.sock not found')
    monkeypatch.setattr(gui, 'CuaDriverStdioTransport', Mock(return_value=transport))
    result = gui.probe_cua_driver_status('/installed/driver', socket_path='/private/host.sock', embedded=True)
    assert result['ready'] is False
    assert '/private/host.sock' not in json.dumps(result)
    transport.stop.assert_called_once()


@pytest.mark.parametrize('binary,contract_ready,socket', [
    (None, False, '/private/host.sock'),
    ('/installed/driver', False, '/private/host.sock'),
    ('/installed/driver', True, None),
])
def test_bound_missing_driver_or_socket_never_falls_back(monkeypatch, binary, contract_ready, socket):
    from unittest.mock import Mock
    monkeypatch.setattr(gui, 'probe_cua_driver_contract', lambda *a, **kw: dict(
        binary=binary, version='0.28.2', ready=contract_ready, reason=None))
    standalone, transport = Mock(), Mock()
    monkeypatch.setattr(gui, '_run_driver_cli', standalone)
    monkeypatch.setattr(gui, 'CuaDriverStdioTransport', transport)
    result = gui.probe_cua_driver_status('/installed/driver', socket_path=socket, embedded=True)
    assert result['ready'] is False and result['can_grant'] is False
    standalone.assert_not_called()
    transport.assert_not_called()


def test_real_native_call_scope_on_executor_thread_keeps_exact_owner_pin(lane, monkeypatch):
    # Execute the real Hermes approval bridge call_scope and real desktop tool handler
    # on a thread with no copied ContextVars. The DB/driver/window remain unit fixtures.
    from deploy.hermes import patch_hermes_approval as approval
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "hermes" / "plugins"))
    from mimi_orchestration import approval_runtime
    from deploy.hermes.plugins.mimi_desktop_gui import handle_desktop_gui
    import sys
    monkeypatch.setitem(sys.modules, 'patch_hermes_approval', approval)
    monkeypatch.setattr(approval, '_approval_runtime', lambda: approval_runtime)
    conn = sqlite3.connect(':memory:', check_same_thread=False)
    conn.execute('CREATE TABLE ui26_approvals (run_id TEXT, document TEXT)')
    authority = approval.ApprovalAuthority(conn, approve=lambda: None, stop=lambda: None)
    bridge = approval.NativeRunApprovalBridge(authority)
    run = SimpleNamespace(run_id='native-run', session_id='s')
    identity = dict(lane.base.auth)
    lane.base.agent._ui26_approval_context = (bridge, run, identity)
    # NativeBinding.is_current depends on a ContextVar absent on this executor.
    lane.base.binding.is_current = lambda: False
    lane.select()
    gui.set_host_runtime(lane.base.runtime, require_bound_context=True)
    def invoke(target_run, target_identity, action='capture'):
        ref = SimpleNamespace(name='desktop_gui', call_id=os.urandom(8).hex(), args={'action': action})
        with bridge.call_scope(target_run, target_identity, ref):
            return json.loads(handle_desktop_gui(ref.args))
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with lane.base.bound():
                assert pool.submit(invoke, run, identity).result()['ok']
                other = SimpleNamespace(run_id='other', session_id='s')
                assert pool.submit(invoke, other, identity).result()['code'] == 'GUI_CONTEXT_UNBOUND'
                with gui.bind_turn_gui_context(None):
                    assert gui.current_turn_gui_context() is None
            assert pool.submit(invoke, run, identity).result()['code'] == 'GUI_CONTEXT_UNBOUND'
        assert lane.base.runtime.execute.call_count == 1
    finally:
        gui.clear_host_runtime(lane.base.runtime)
        conn.close()


def test_general_policy_cannot_broaden_window_resolver(lane):
    lane.base.policy = dict(remote_desktop=True, gui=True)
    lane.select()
    with lane.base.bound() as ctx:
        assert not ctx.runtime.execute('type', {'text': 'no'})['ok']
        assert ctx.runtime.execute('capture', {})['ok']


def test_driver_readiness_required_for_root_readback(lane):
    lane.authority.readiness = lambda env: dict(ready=False)
    assert lane.authority.readback(lane.base.auth, 's')['code'] == 'WINDOW_DRIVER_UNAVAILABLE'
    assert lane.base.service.targets(lane.base.auth, 's')['targets'] == []


@pytest.mark.parametrize('action', ['capture', 'observe'])
def test_native_capture_verifies_title_before_persisting(lane, tmp_path, action):
    from deploy.mimi_cli.tests.test_v17_w07_native_gui import FakeTransport
    from deploy.mimi_cli.desktop_window_grant import WindowReadRuntime
    import threading
    transport = FakeTransport()
    runtime = gui.NativeGuiRuntime(transport_factory=lambda *args: transport,
        screenshot_dir=tmp_path / 'shots')
    env, _ = lane.authority.target(lane.base.auth, 's')
    guarded = gui.GuardedGuiRuntime(runtime, threading.RLock(), lambda: None)
    proxy = WindowReadRuntime(guarded, env, 's', lane.grant)
    try:
        failed = proxy.execute(action, {'mode': 'vision'})
        assert failed['code'] == 'WINDOW_IDENTITY_CHANGED'
        assert not list((tmp_path / 'shots').rglob('*.png'))
        lane.grant['title'] = 'Doc'
        succeeded = proxy.execute(action, {'mode': 'vision'})
        assert succeeded['ok'] and succeeded['screenshot_path']
        assert all(name == 'get_window_state' and args['pid'] == 123 and args['window_id'] == 456
                   for name, args in transport.calls)
    finally:
        runtime.close()


def test_revocation_during_driver_readback_withholds_result(lane):
    lane.select()
    def capture(*args, **kwargs):
        lane.grant['revoked'] = True
        lane.save()
        return dict(ok=True, png_b64='fixture-only')
    lane.base.runtime.execute.side_effect = capture
    with lane.base.bound() as ctx:
        result = ctx.runtime.execute('capture', {})
        assert result['code'] == 'WINDOW_GRANT_CHANGED' and 'png_b64' not in result
