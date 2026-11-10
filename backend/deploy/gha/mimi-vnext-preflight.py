"""Offline staged-plugin check, run before the production gateway is drained.

The child executes the ordinary managed run path with an in-memory receipt sink,
controlled model callback and empty process registry. It does not certify a
provider, native dispatch or production approval round trip.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def run_staged_preflight(payload, *, python, stage, user=None):
    """Run a fresh interpreter that cannot borrow source or installed .pth files."""
    payload, stage, python = Path(payload), Path(stage), Path(python)
    # Only the public source payload is made readable, never the later config
    # backup or the entire stage. Root may have created these dirs with umask 077.
    for path in [payload, *payload.rglob('*')]:
        if path.is_symlink():
            raise RuntimeError('StagedPreflightSymlink')
        path.chmod(0o755 if path.is_dir() else 0o644)
    probe = stage / 'import-preflight'
    probe.mkdir(mode=0o700)
    home, work = probe / 'home', probe / 'work'
    home.mkdir(mode=0o700)
    work.mkdir(mode=0o700)
    if user is not None:
        import pwd
        identity = pwd.getpwnam(user)
        for path in (probe, home, work):
            os.chown(path, identity.pw_uid, identity.pw_gid)
    command = [str(python), '-I', '-S', '-B', str(Path(__file__).resolve()),
               str((payload / 'deploy/hermes/plugins').resolve())]
    env = {'HOME': str(home.resolve()), 'HERMES_HOME': str(home.resolve()),
           'PATH': str(python.parent) + ':/usr/bin:/bin'}
    if user is not None:
        env.update(USER=user, LOGNAME=user)
        launcher = shutil.which('runuser')
        if launcher is None:
            raise RuntimeError('StagedPreflightRunuserMissing')
        command = [str(Path(launcher).resolve()), '-u', user, '--', 'env', '-i',
                   *[key + '=' + value for key, value in env.items()], *command]
    try:
        result = subprocess.run(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=25, check=True)
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or '')[-2000:].strip()
        raise RuntimeError('StagedPluginRuntimeFailed: ' + detail) from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError('StagedPluginRuntimeTimedOut') from error
    try:
        report = json.loads(result.stdout.splitlines()[-1])
    except (IndexError, ValueError) as error:
        raise RuntimeError('StagedPluginRuntimeInvalidReport') from error
    if report.get('stage') != 'staged_plugin_runtime_pass':
        raise RuntimeError('StagedPluginRuntimeNotPassed')
    return report


def verify(plugins):
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise RuntimeError('IsolatedPreflightRequired')

    def offline(event, args):
        # These hooks catch accidental dependencies; this diagnostic is not an
        # OS sandbox. In particular, never import Hermes' state-restoring registry.
        if event in ('socket.connect', 'socket.getaddrinfo', 'sqlite3.connect',
                     'subprocess.Popen', 'os.system', 'os.posix_spawn'):
            raise RuntimeError('PreflightExternalEffectForbidden:' + event)
        if event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            raise RuntimeError('PreflightExternalEffectForbidden:file_write')
    sys.addaudithook(offline)
    plugins = Path(plugins).resolve(strict=True)
    package = plugins / 'mimi_orchestration'
    sys.path.insert(0, str(plugins))
    import importlib.util
    if importlib.util.find_spec('deploy') is not None:
        raise RuntimeError('PreflightSourceTreeVisible')
    import mimi_orchestration
    from mimi_orchestration import approval_runtime, native_bridge
    for module, name in ((mimi_orchestration, '__init__.py'),
                         (native_bridge, 'native_bridge.py'),
                         (approval_runtime, 'approval_runtime.py')):
        if Path(module.__file__).resolve() != package / name:
            raise RuntimeError('StagedPluginOriginMismatch:' + name)

    from types import ModuleType, SimpleNamespace
    tools = ModuleType('tools')
    tools.__path__ = []
    registry = ModuleType('tools.process_registry')
    registry.process_registry = SimpleNamespace(running_owned_by=lambda owner: [], get=lambda sid: None)
    sys.modules.update({'tools': tools, 'tools.process_registry': registry})
    events, calls = [], []
    bridge = SimpleNamespace(input_bridge=None, on_loop=lambda method, *args: events.append(args))
    basis = {'task_revision': 1, 'dependency_results': {}, 'required_input_ids': []}
    ticket = native_bridge._Ticket(bridge, 'preflight', basis, {'delegation_id': 'preflight'}, {})
    child = SimpleNamespace(session_id='preflight', _subagent_id='preflight',
                            _mimi_native_cleaned=True, _mimi_native_closed=True)
    ticket.track_child(child)
    receipt = {'results': [{'status': 'completed', 'summary': 'offline packaging check'}]}
    parent_call, parent_effect = object(), object()
    call_token = approval_runtime._native_call.set(parent_call)
    effect_token = approval_runtime._effect_active.set(parent_effect)
    try:
        def native(unit, *, honor_parent_interrupt):
            if (honor_parent_interrupt is not False or approval_runtime._native_call.get() is not None
                    or approval_runtime._effect_active.get() is not None):
                raise RuntimeError('StagedChildApprovalScopeNotIsolated')
            calls.append(True)
            return receipt
        result = ticket.run(SimpleNamespace(children=[(None, None, child)]), native)
        if (result != receipt or calls != [True] or not ticket.finished or not ticket.quiet
                or [event[1] for event in events] != ['execution_started', 'execution_finished', 'execution_quiet']
                or events[1][2]['receipt'] != receipt):
            raise RuntimeError('StagedChildExecutionIncomplete')
        if (approval_runtime._native_call.get() is not parent_call
                or approval_runtime._effect_active.get() is not parent_effect):
            raise RuntimeError('StagedParentApprovalScopeNotRestored')
    finally:
        approval_runtime._effect_active.reset(effect_token)
        approval_runtime._native_call.reset(call_token)
    return {'stage': 'staged_plugin_runtime_pass', 'native_callback_calls': len(calls),
            'events': [event[1] for event in events], 'model': 'controlled_callback',
            'isolated': bool(sys.flags.isolated), 'no_site': bool(sys.flags.no_site),
            'no_bytecode': sys.dont_write_bytecode,
            'native_bridge': str(Path(native_bridge.__file__).resolve()),
            'approval_runtime': str(Path(approval_runtime.__file__).resolve())}


if __name__ == '__main__':
    print(json.dumps(verify(sys.argv[1]), sort_keys=True))
