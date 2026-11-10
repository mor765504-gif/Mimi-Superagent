"""Approval scopes must work in the deployed plugin, without the source tree."""
import contextvars
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from types import ModuleType, SimpleNamespace

import pytest


PLUGIN = Path(__file__).resolve().parents[1]
PATCH = PLUGIN.parents[1] / 'patch_hermes_approval.py'


@pytest.fixture
def installed(tmp_path):
    package = tmp_path / 'plugins/mimi_orchestration'
    shutil.copytree(PLUGIN, package, ignore=shutil.ignore_patterns('tests', '__pycache__', '*.pyc'))
    return package


def isolated(code, *args, cwd):
    # -I ignores the parent source PYTHONPATH; -S also excludes installed .pth.
    return subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, *map(str, args)],
                          cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=20)


@pytest.mark.parametrize('interactive', [False, True])
def test_installed_child_runs_without_source_checkout(installed, tmp_path, interactive):
    result = isolated(r'''
import contextlib, contextvars, importlib.util, pathlib, sys, threading, types
package = pathlib.Path(sys.argv[1])
interactive = sys.argv[2] == 'True'
sys.path.insert(0, str(package.parent))
assert importlib.util.find_spec('deploy') is None
from mimi_orchestration import native_bridge
assert pathlib.Path(native_bridge.__file__).resolve().parent == package.resolve()
# Do not import Hermes' real process registry, which restores durable jobs at
# module import. This fixture has no processes or business state to recover.
tools = types.ModuleType('tools'); tools.__path__ = []
registry = types.ModuleType('tools.process_registry')
registry.process_registry = types.SimpleNamespace(running_owned_by=lambda owner: [], get=lambda sid: None)
sys.modules.update({'tools': tools, 'tools.process_registry': registry})
events = []
bridge = types.SimpleNamespace(input_bridge=None, on_loop=lambda method, *args: events.append(args))
resolved = {}
child = types.SimpleNamespace(_ui26_approval_context='previous')
if interactive:
    callbacks = {}
    session = contextvars.ContextVar('native_session', default='parent')
    ports = {name: types.ModuleType(name) for name in ('tools.approval',
        'tools.approval_context', 'gateway', 'gateway.platforms',
        'gateway.platforms.api_server', 'gateway.run', 'ui26_native_turn')}
    ports['tools.approval'].register_gateway_notify = lambda key, cb: callbacks.__setitem__(key, cb)
    ports['tools.approval'].unregister_gateway_notify = lambda key: callbacks.pop(key, None)
    ports['tools.approval_context'].set_current_session_key = session.set
    ports['tools.approval_context'].reset_current_session_key = session.reset
    ports['gateway.platforms.api_server']._approval_event_choices = lambda **kw: ['once', 'deny']
    ports['gateway.run']._redact_approval_command = lambda command: 'redacted'
    binding = types.SimpleNamespace(validate=lambda: {'principal': 'owner', 'core_profile': 'default', 'native_sid': 'session'})
    ports['ui26_native_turn'].validate_ref = lambda runner, ref: binding.validate()
    ports['ui26_native_turn'].ReferenceBinding = lambda runner, ref: binding
    ports['ui26_native_turn'].operation_scope = lambda value: contextlib.nullcontext(value)
    sys.modules.update(ports)
    def bind_agent(agent, run):
        old = agent._ui26_approval_context
        agent._ui26_approval_context = run.run_id
        return old, lambda previous: setattr(agent, '_ui26_approval_context', previous)
    approvals = types.SimpleNamespace(
        identity_for_run=lambda run: {},
        authority=types.SimpleNamespace(_identity=lambda facts, sid: ('owner', 'default')),
        managed_runs={}, managed_lock=threading.RLock(), bind_agent=bind_agent)
    resolved = {'ui26_turn_ref': object(), 'ui26_runner': types.SimpleNamespace(_ui26_approval_bridge=approvals),
                'origin_ui_session_id': 'session'}
ticket = native_bridge._Ticket(bridge, 'attempt', {'task_revision': 1}, {'delegation_id': 'native'}, resolved)
receipt = {'results': [{'status': 'completed', 'summary': 'controlled result'}]}
def native(unit, *, honor_parent_interrupt):
    assert honor_parent_interrupt is False
    if interactive:
        assert session.get() == child._ui26_approval_context == 'managed_attempt'
        assert 'managed_attempt' in callbacks and 'managed_attempt' in approvals.managed_runs
    return receipt
assert ticket.run(types.SimpleNamespace(children=[(None, None, child)]), native) == receipt
if interactive:
    assert session.get() == 'parent' and child._ui26_approval_context == 'previous'
    assert not callbacks and not approvals.managed_runs
assert [event[1] for event in events] == ['execution_started', 'execution_finished', 'execution_quiet']
assert events[1][2]['receipt'] == receipt
assert ticket.finished and ticket.quiet
assert importlib.util.find_spec('deploy') is None
print('INSTALLED_CHILD_PASS')
''', installed, interactive, cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'INSTALLED_CHILD_PASS' in result.stdout


def patch_alias():
    spec = importlib.util.spec_from_file_location('patch_hermes_approval', PATCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_both_patch_names_share_the_plugin_approval_state():
    from deploy.hermes import patch_hermes_approval as qualified
    top_level = patch_alias()
    assert qualified._native_call is top_level._native_call
    assert qualified._effect_active is top_level._effect_active
    from mimi_orchestration import approval_runtime as runtime
    for name in ('_native_call', '_effect_active', 'managed_child_approval_scope',
                 'managed_child_interactive_scope'):
        assert getattr(qualified, name) is getattr(runtime, name)
        assert getattr(top_level, name) is getattr(runtime, name)


@pytest.mark.parametrize('exceptional', [False, True])
def test_child_scope_clears_both_parent_states_and_restores_on_exit(exceptional):
    from deploy.hermes import patch_hermes_approval as approval
    other_patch = patch_alias()
    parent = {'native': True, 'bridge': approval.NativeRunApprovalBridge(None),
              'effect_started': True, 'approval_ids': []}
    lease = (parent, {'live': False})
    call_token = approval._native_call.set(parent)
    effect_token = approval._effect_active.set(lease)
    try:
        def child():
            try:
                with other_patch.managed_child_approval_scope():
                    assert approval._native_call.get() is None
                    assert approval._effect_active.get() is None
                    assert approval._native_guarded_effect(lambda: 'child-effect') == 'child-effect'
                    if exceptional:
                        raise RuntimeError('child failure')
            finally:
                assert approval._native_call.get() is parent
                assert approval._effect_active.get() is lease
        if exceptional:
            with pytest.raises(RuntimeError, match='child failure'):
                contextvars.copy_context().run(child)
        else:
            contextvars.copy_context().run(child)
        assert approval._native_call.get() is parent
        assert approval._effect_active.get() is lease
        with pytest.raises(approval.ApprovalError, match='closure already claimed'):
            approval._native_guarded_effect(lambda: 'must not execute')
    finally:
        approval._effect_active.reset(effect_token)
        approval._native_call.reset(call_token)


@pytest.fixture
def native_approval_ports(monkeypatch):
    """Only the external Hermes callback/session ports are controlled here."""
    callbacks = {}
    session = contextvars.ContextVar('test_native_session', default='parent-session')
    modules = {name: ModuleType(name) for name in (
        'tools', 'tools.approval', 'tools.approval_context', 'gateway',
        'gateway.platforms', 'gateway.platforms.api_server', 'gateway.run')}
    for name in ('tools', 'gateway', 'gateway.platforms'):
        modules[name].__path__ = []
    modules['tools.approval'].register_gateway_notify = lambda key, cb: callbacks.__setitem__(key, cb)
    modules['tools.approval'].unregister_gateway_notify = lambda key: callbacks.pop(key, None)
    modules['tools.approval_context'].set_current_session_key = session.set
    modules['tools.approval_context'].reset_current_session_key = session.reset
    modules['gateway.platforms.api_server']._approval_event_choices = lambda **kw: ['once', 'deny']
    modules['gateway.run']._redact_approval_command = lambda command: 'redacted-command'
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    return callbacks, session


@pytest.mark.parametrize('exceptional', [False, True])
def test_interactive_scope_restores_child_binding_and_native_ports(native_approval_ports, exceptional):
    from deploy.hermes import patch_hermes_approval as approval
    from mimi_orchestration.approval_runtime import managed_child_interactive_scope
    callbacks, session = native_approval_ports
    identity = {'authenticated': True, 'principal': 'owner', 'profile': 'default'}
    bridge = approval.NativeRunApprovalBridge(SimpleNamespace(_identity=lambda facts, sid: ('owner', 'default')))
    bridge.identity_for_run = lambda run: identity
    bridge.managed_runs, bridge.managed_lock = {}, threading.RLock()
    pending = []
    bridge.pending = lambda run, event: pending.append((run, event))
    previous = object()
    agent = SimpleNamespace(_ui26_approval_context=previous)
    binding = SimpleNamespace(validate=lambda: {'principal': 'owner', 'core_profile': 'default',
                                               'native_sid': 'session'})
    def child():
        with managed_child_interactive_scope(bridge, agent, attempt_id='attempt', session_id='session',
                binding=binding, stop=lambda: None, stopped=lambda: False):
            run = bridge.managed_runs['managed_attempt']['run']
            assert session.get() == 'managed_attempt'
            assert agent._ui26_approval_context == (bridge, run, identity)
            callbacks['managed_attempt']({'command': 'private command'})
            assert pending == [(run, {'command': 'redacted-command', 'choices': ['once', 'deny']})]
            if exceptional:
                raise RuntimeError('child failure')
    if exceptional:
        with pytest.raises(RuntimeError, match='child failure'):
            child()
    else:
        child()
    assert callbacks == {}
    assert session.get() == 'parent-session'
    assert agent._ui26_approval_context is previous
    assert bridge.managed_runs == {}


def test_interactive_scope_rejects_foreign_lineage_without_registering(native_approval_ports):
    from mimi_orchestration.approval_runtime import managed_child_interactive_scope
    callbacks, session = native_approval_ports
    bridge = SimpleNamespace(authority=SimpleNamespace(_identity=lambda facts, sid: ('owner', 'default')),
                             identity_for_run=lambda run: {}, managed_runs={}, managed_lock=threading.RLock())
    binding = SimpleNamespace(validate=lambda: {'principal': 'other', 'core_profile': 'default',
                                               'native_sid': 'session'})
    with pytest.raises(PermissionError, match='managed_approval_lineage_mismatch'):
        with managed_child_interactive_scope(bridge, object(), attempt_id='attempt', session_id='session',
                binding=binding, stop=lambda: None, stopped=lambda: False):
            pytest.fail('foreign lineage entered')
    assert callbacks == {} and bridge.managed_runs == {}
    assert session.get() == 'parent-session'


def test_standalone_patch_cli_keeps_working_without_the_plugin(tmp_path):
    from deploy.hermes import patch_hermes_approval as approval
    script = tmp_path / 'patch_hermes_approval.py'
    shutil.copy2(PATCH, script)
    native = tmp_path / 'native'
    for name, edits in approval.EDITS.items():
        target = native / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('\n'.join(old for old, new in edits))
    code = r'''
import importlib.util, runpy, sys
assert importlib.util.find_spec('mimi_orchestration') is None
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
assert 'mimi_orchestration.approval_runtime' not in sys.modules
'''
    first = isolated(code, script, native, cwd=tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr
    assert 'patched:' in first.stdout
    before = {p: p.read_bytes() for p in native.rglob('*.py')}
    second = isolated(code, script, native, cwd=tmp_path)
    assert second.returncode == 0, second.stdout + second.stderr
    assert {p: p.read_bytes() for p in before} == before
