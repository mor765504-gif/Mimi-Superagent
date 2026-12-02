"""Inert dispatch regressions for host-selected read-window turns."""
import ast
import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from deploy.mimi_cli import native_gui_runtime as gui
from deploy.mimi_cli.mimi_kernel import (
    _WINDOW_SEAMS, owned_web_turn_browser_sources, patch_window_turn_sources,
    unpatch_window_turn_source,
)
from deploy.mimi_cli.tests import test_mobile_desktop_target as desktop_tests


def schema(name):
    return {'type': 'function', 'function': {'name': name}}


@pytest.fixture
def lane():
    base = desktop_tests.DesktopTargetTests()
    base.setUp()
    base.agent.tools = [schema(n) for n in ('desktop_gui', 'terminal', 'read_file', 'delegate_task')]
    base.policy = {}
    grant = SimpleNamespace(target=lambda identity, sid: (
        gui.EnvironmentIdentity.from_mapping(base.env),
        {'window_grant': dict(pid=123, window_id=456, title='fixture')}))
    base.app.services['desktop_window_grant'] = grant
    return base


DENIED = ['terminal', 'read_file', 'write_file', 'browser', 'browser_navigate',
          'mimi_browser', 'execute_code', 'delegate_task', 'tool_call', 'tool_search',
          'multi_tool_use.parallel', 'connector_batch']


@pytest.mark.parametrize('name', DENIED)
def test_only_desktop_at_dispatch_even_without_thread_context(lane, name):
    lane.select()
    effect = Mock()
    with lane.bound():
        assert lane.agent.tools == [schema('desktop_gui')]
        with ThreadPoolExecutor(max_workers=1) as pool:
            def invoke():
                gui.enforce_window_turn_tool(name, lane.agent)
                effect()
            with pytest.raises(PermissionError):
                pool.submit(invoke).result()
    effect.assert_not_called()
    lane.runtime.execute.assert_not_called()


def test_allowed_tool_does_not_broaden_read_grant(lane):
    lane.select()
    with lane.bound() as ctx:
        gui.enforce_window_turn_tool('desktop_gui', lane.agent)
        assert ctx.runtime.execute('capture', {})['ok']
        assert not ctx.runtime.execute('capture', {'app': 'anything'})['ok']
        assert not ctx.runtime.execute('type', {'text': 'inert'})['ok']
    assert lane.runtime.execute.call_count == 1


@pytest.mark.parametrize('change', ['login', 'lease', 'route', 'operation', 'selection'])
def test_every_effect_revalidates_and_old_agent_stays_closed(lane, change):
    lane.select()
    with lane.bound():
        gui.enforce_window_turn_tool('desktop_gui', lane.agent)
        if change == 'login': lane.auth['allowed_sessions'] = []
        if change == 'lease': lane.env['lease_id'] = 'new'
        if change == 'route': lane.route['revision'] += 1
        if change == 'operation': lane.binding.validate = Mock(side_effect=PermissionError('revoked'))
        if change == 'selection': lane.select(target=None)
        with pytest.raises(Exception):
            gui.enforce_window_turn_tool('desktop_gui', lane.agent)
    with pytest.raises(Exception):
        gui.enforce_window_turn_tool('desktop_gui', lane.agent)
    lane.runtime.execute.assert_not_called()


def test_revoked_selection_cannot_become_unconfined_next_turn(lane):
    lane.select()
    lane.env['lease_id'] = 'replaced'
    assert lane.service.targets(lane.auth, 's')['selected_id'] is None
    with pytest.raises(PermissionError, match='WINDOW_TURN_SELECTION_UNAVAILABLE'):
        with lane.bound():
            pytest.fail('stale selected-window task forwarded')
    lane.select(target=None)  # explicit deselection permits ordinary content chat
    with lane.bound():
        gui.enforce_window_turn_tool('terminal', lane.agent)
    lane.runtime.execute.assert_not_called()


def test_missing_schema_fails_closed(lane):
    lane.select()
    lane.agent.tools = [schema('terminal')]
    with lane.bound():
        assert lane.agent.tools == []
        for name in ('desktop_gui', 'terminal'):
            with pytest.raises(PermissionError, match='SCHEMA_UNAVAILABLE'):
                gui.enforce_window_turn_tool(name, lane.agent)


def test_normal_and_explicit_general_scopes_preserved(lane):
    with lane.bound():
        for name in DENIED:
            gui.enforce_window_turn_tool(name, lane.agent)
    lane.policy = dict(remote_desktop=True, gui=True)
    lane.select()
    original = deepcopy(lane.agent.tools)
    with lane.bound():
        assert lane.agent.tools == original
        for name in DENIED:
            gui.enforce_window_turn_tool(name, lane.agent)


def inert_sources():
    return {
        'agent/tool_executor.py': '''def _parse_tool_call(agent, tool_call, flatten_probe=False):
    return effect()
def _dispatch_authorized_once(agent, ref):
    def _mimi_execute():
        return effect()
    before_final()
    return _mimi_execute()
def _run_agent_tool_execution_middleware(agent, function_name):
    return effect()
''',
        'agent/agent_runtime_helpers.py': '''def invoke_tool(agent, function_name):
    return effect()
''',
        'model_tools.py': '''def handle_function_call(function_name):
    return effect()
def _execute_tool(function_name):
    def _dispatch(next_args):
        return effect()
    return _dispatch({})
''',
    }


def test_generated_dispatch_blocks_direct_bridge_and_waited_calls(lane):
    sources = inert_sources()
    planned = patch_window_turn_sources(sources)
    assert patch_window_turn_sources(planned) == planned
    for path in sources:
        assert unpatch_window_turn_source(planned[path], path) == sources[path]
    effect = Mock()
    modules = {}
    for path, source in planned.items():
        namespace = dict(effect=effect, before_final=lambda: None)
        exec(compile(source, path, 'exec'), namespace)
        modules[path] = namespace
    executor = modules['agent/tool_executor.py']
    lane.select()
    with lane.bound():
        for name in DENIED:
            calls = [
                lambda: executor['_parse_tool_call'](lane.agent, SimpleNamespace(function=SimpleNamespace(name=name))),
                lambda: executor['_dispatch_authorized_once'](lane.agent, SimpleNamespace(name=name)),
                lambda: executor['_run_agent_tool_execution_middleware'](lane.agent, name),
                lambda: modules['agent/agent_runtime_helpers.py']['invoke_tool'](lane.agent, name),
                lambda: modules['model_tools.py']['handle_function_call'](name),
                lambda: modules['model_tools.py']['_execute_tool'](name),
            ]
            for call in calls:
                with pytest.raises(PermissionError): call()
        # A real boundary regression: revocation happens after dispatch admission,
        # while waiting, and before the inert final effect closure.
        executor['before_final'] = lambda: lane.select(target=None)
        with pytest.raises(Exception):
            executor['_dispatch_authorized_once'](lane.agent, SimpleNamespace(name='desktop_gui'))
    effect.assert_not_called()


def launch_source():
    # Minimal verbatim _RunLaunch from the pinned kernel, after the owned
    # turn-author patch and before the window fence upgrade. Keep slots and
    # native constructor/methods: SimpleNamespace hides descriptor regressions.
    return '''import asyncio
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
@dataclass(slots=True)
class _RunLaunch:
    """State for an admitted run's background task; contextvars are captured here
    because the task outlives the request (and its middleware profile scope)."""

    owner: Any
    run_id: str
    queue: "asyncio.Queue[Optional[Dict]]"
    session_id: str
    gateway_session_key: Optional[str]
    declared_selected: bool
    user_message: str
    conversation_history: List[Dict[str, str]]
    # #98619: only continuation paths that reload session history may grant wake authority —
    # a previous_response_id continuation consumes its ResponseStore snapshot instead, and a
    # caller-supplied conversation_history is authoritative for the turn; neither consumes a
    # SessionDB delivery row, so both stay default-denied.
    session_history_delivery: bool
    agent_kwargs: dict  # ``_create_agent`` keyword arguments (prompt, model overrides, route, room policy)
    request_profile: Any
    browser_control_principal: Any
    browser_control_transport_family: Any
    turn_author: Optional[Dict[str, Any]] = None  # memory-attribution label only; grants nothing

    @property
    def approval_session_key(self) -> str:
        # Isolated per run: session ids are conversation scopes, not authorization namespaces.
        return self.run_id

    def put_event(self, event: Optional[Dict]) -> None:
        """Enqueue only while this run still owns live transport state."""
        if self.owner._run_streams.get(self.run_id) is self.queue:
            self.queue.put_nowait(event)
'''


def make_launch(cls):
    return cls(owner=SimpleNamespace(_run_streams={}), run_id='run-1', queue=None,
               session_id='s', gateway_session_key=None, declared_selected=False,
               user_message='inert', conversation_history=[], session_history_delivery=False,
               agent_kwargs={}, request_profile=None, browser_control_principal=None,
               browser_control_transport_family=None)


def legacy_conversation_source():
    canonical = Path('deploy/hermes/ui26_native_turn.py').read_text()
    start = canonical.index('    # Host-only selection service')
    end = canonical.index('    with operation_scope(binding), memory_evidence_scope', start)
    legacy = canonical[:start] + canonical[end:]
    legacy = legacy.replace(
        '    with operation_scope(binding), memory_evidence_scope(agent, binding), _media_cm, desktop_cm, chat_app_capture(binding, turn, agent):',
        '    with memory_evidence_scope(agent, binding), _media_cm:',
    )
    return legacy.replace('        with gateway_turn(binding.runner, turn, agent):',
                          '        with operation_scope(binding), gateway_turn(binding.runner, turn, agent):')


def write_owned_kernel(root):
    kernel = root / 'kernel'
    (kernel / 'gateway/platforms').mkdir(parents=True)
    (kernel / 'agent').mkdir()
    (kernel / '.ui26-isolated-native').write_bytes(b'mimi-owned\n')
    sources = dict(inert_sources(), **{
        'gateway/platforms/api_server.py': 'class API:\n    def factory(self):\n        from ui26_native_turn import factory_kwargs  # ui26-native-turn-v1\n',
        'ui26_native_turn.py': legacy_conversation_source(),
        'gateway/platforms/api_server_runs.py': launch_source(),
    })
    sources['model_tools.py'] += 'class Model:\n    def tools(self):\n        if True:\n            filtered_tools = assembly.tool_defs\n'
    for path, source in sources.items():
        (kernel / path).write_text(source)
    return kernel


def test_existing_owned_entry_upgrades_and_reentry_is_noop(tmp_path):
    kernel = write_owned_kernel(tmp_path)
    with owned_web_turn_browser_sources(tmp_path):
        namespace = {}
        exec((kernel/'gateway/platforms/api_server_runs.py').read_text(), namespace)
        run = make_launch(namespace['_RunLaunch'])
        run._mimi_window_tool_guard = lambda: None
        assert run._mimi_window_tool_guard is not None
        for path in _WINDOW_SEAMS:
            assert 'mimi-window-dispatch-v18' in (kernel/path).read_text()
        assert (kernel/'ui26_native_turn.py').read_text() == Path('deploy/hermes/ui26_native_turn.py').read_text()
    with patch('deploy.mimi_cli.mimi_kernel.os.replace', side_effect=AssertionError('unneeded write')):
        with owned_web_turn_browser_sources(tmp_path):
            pass


def test_unknown_upgrade_seam_aborts_before_any_write(tmp_path):
    kernel = write_owned_kernel(tmp_path)
    (kernel/'agent/agent_runtime_helpers.py').write_text('# unsupported kernel\n')
    before = {p: p.read_bytes() for p in kernel.rglob('*.py')}
    with pytest.raises(ValueError, match='missing_window_dispatch_seam'):
        with owned_web_turn_browser_sources(tmp_path):
            pytest.fail('unknown kernel started')
    assert before == {p: p.read_bytes() for p in before}


def test_native_executor_scope_without_contextvars_and_late_direct_call(lane, monkeypatch):
    lane.select()
    bridge, run = object(), SimpleNamespace(session_id='s')
    identity = deepcopy(lane.auth)
    lane.agent._ui26_approval_context = (bridge, run, identity)
    call = dict(native=True, bridge=bridge, run=run, identity=identity,
                ref=SimpleNamespace(name='desktop_gui'))
    def current_call(*, require_desktop=True):
        return call if not require_desktop or call['ref'].name == 'desktop_gui' else None
    monkeypatch.setattr(gui, '_native_gui_call_scope', current_call)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with lane.bound():
            pool.submit(gui.enforce_window_turn_tool, 'desktop_gui').result()
            call['ref'].name = 'terminal'
            with pytest.raises(PermissionError):
                pool.submit(gui.enforce_window_turn_tool, 'terminal').result()
            call['ref'].name = 'desktop_gui'
        with pytest.raises(PermissionError, match='native_turn_ended'):
            pool.submit(gui.enforce_window_turn_tool, 'desktop_gui').result()
    lane.runtime.execute.assert_not_called()


def test_selected_desktop_schema_is_direct_without_manufacturing_tools():
    from deploy.mimi_cli.mimi_kernel import preserve_web_browser_definition
    desktop, bridge = schema('desktop_gui'), schema('tool_call')
    assert preserve_web_browser_definition([bridge], [desktop]) == [bridge, desktop]
    assert preserve_web_browser_definition([bridge], []) == [bridge]


def test_unselected_turn_masks_outer_window_scope(lane):
    lane.select()
    with lane.bound():
        with gui.bind_turn_gui_context(None):
            gui.enforce_window_turn_tool('terminal', SimpleNamespace())
        with pytest.raises(PermissionError):
            gui.enforce_window_turn_tool('terminal', lane.agent)


def test_conversation_upgrade_preserves_unrelated_source_and_rejects_unknown():
    from deploy.mimi_cli.mimi_kernel import patch_window_conversation_source
    canonical = Path('deploy/hermes/ui26_native_turn.py').read_text()
    assert patch_window_conversation_source(canonical) == canonical
    legacy = legacy_conversation_source()
    legacy += '\n# unrelated operator helper\ndef custom_helper():\n    return 42\n'
    upgraded = patch_window_conversation_source(legacy)
    assert upgraded == canonical + '\n# unrelated operator helper\ndef custom_helper():\n    return 42\n'
    assert patch_window_conversation_source(upgraded) == upgraded
    with pytest.raises(ValueError, match='unsupported_window_conversation_seam'):
        patch_window_conversation_source('# unknown helper\n')


def test_conversation_upgrade_handles_pre_chat_app_capture_and_prior_scopes():
    from deploy.mimi_cli.mimi_kernel import patch_window_conversation_source
    canonical = Path('deploy/hermes/ui26_native_turn.py').read_text()
    chat_start = canonical.index('@contextmanager\ndef chat_app_capture(')
    conv_start = canonical.index('@contextmanager\ndef conversation(')
    without_chat_def = canonical[:chat_start] + canonical[conv_start:]
    pre_chat_desktop = without_chat_def.replace(
        '    with operation_scope(binding), memory_evidence_scope(agent, binding), _media_cm, desktop_cm, chat_app_capture(binding, turn, agent):',
        '    with operation_scope(binding), memory_evidence_scope(agent, binding), _media_cm, desktop_cm:',
    )
    assert patch_window_conversation_source(pre_chat_desktop) == pre_chat_desktop
    prior_pre_chat = pre_chat_desktop.replace(
        '    if binding is None or desktop is None:\n        agent._mimi_window_tool_guard = None\n',
        '',
    ).replace(
        '    with operation_scope(binding), memory_evidence_scope(agent, binding), _media_cm, desktop_cm:',
        '    with memory_evidence_scope(agent, binding), _media_cm, desktop_cm:',
    ).replace(
        '        with gateway_turn(binding.runner, turn, agent):',
        '        with operation_scope(binding), gateway_turn(binding.runner, turn, agent):',
    )
    assert patch_window_conversation_source(prior_pre_chat) == pre_chat_desktop
    with_chat_def_but_prior_scope = canonical.replace(
        '    with operation_scope(binding), memory_evidence_scope(agent, binding), _media_cm, desktop_cm, chat_app_capture(binding, turn, agent):',
        '    with operation_scope(binding), memory_evidence_scope(agent, binding), _media_cm, desktop_cm:',
    )
    assert patch_window_conversation_source(with_chat_def_but_prior_scope) == canonical
    with pytest.raises(ValueError, match='unsupported_window_conversation_scope'):
        patch_window_conversation_source(without_chat_def)


def test_compression_does_not_forward_selected_window_as_unconfined(lane):
    lane.select()
    lane.auth['allowed_sessions'].append('new-head')
    lane.turn.session_id = lane.agent.session_id = 'new-head'
    lane.binding.validate = lambda: dict(native_sid='s', effective_native_sid='new-head')
    with pytest.raises(PermissionError, match='WINDOW_TURN_SELECTION_UNAVAILABLE'):
        with lane.bound():
            pytest.fail('selection silently lost across native lineage')
    lane.runtime.execute.assert_not_called()


def test_slotted_native_launch_keeps_guard_through_freeze_and_late_dispatch(lane, monkeypatch):
    # When supplied, execute the actual prepared kernel class without importing
    # its gateway or starting any service. The portable seam is the verbatim
    # pinned descriptor above, not a substitute permissive launch object.
    source = launch_source()
    if os.environ.get('MIMI_BROWSER_NATIVE_KERNEL'):
        source = (Path(os.environ['MIMI_BROWSER_NATIVE_KERNEL']) /
                  'gateway/platforms/api_server_runs.py').read_text()
    sources = dict(inert_sources(), **{'gateway/platforms/api_server_runs.py': source})
    planned = patch_window_turn_sources(sources)
    tree = ast.parse(planned['gateway/platforms/api_server_runs.py'])
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == '_RunLaunch')
    namespace = {}
    exec('import asyncio\nfrom dataclasses import dataclass\nfrom typing import Any, Dict, List, Optional', namespace)
    exec(compile(ast.Module(body=[cls], type_ignores=[]), '<native-_RunLaunch>', 'exec'), namespace)
    run = make_launch(namespace['_RunLaunch'])
    assert not hasattr(run, '__dict__')
    assert run._mimi_window_tool_guard is None
    assert run.approval_session_key == 'run-1'
    with pytest.raises(AttributeError):
        run.unowned_field = True
    lane.select()
    bridge, identity = object(), deepcopy(lane.auth)
    lane.agent._ui26_approval_context = (bridge, run, identity)
    call = dict(native=True, bridge=bridge, run=run, identity=identity,
                ref=SimpleNamespace(name='desktop_gui'))
    monkeypatch.setattr(gui, '_native_gui_call_scope', lambda **_: call)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with lane.bound() as ctx:
            assert run._mimi_window_tool_guard is ctx.tool_guard
            pool.submit(gui.enforce_window_turn_tool, 'desktop_gui').result()
            with pytest.raises(PermissionError, match='WINDOW_TURN_TOOL_DENIED'):
                pool.submit(gui.enforce_window_turn_tool, 'terminal').result()
            # A frozen/revoked operation must be checked at dispatch time.
            lane.binding.validate = Mock(side_effect=PermissionError('operation_frozen'))
            with pytest.raises(PermissionError, match='operation_frozen'):
                pool.submit(gui.enforce_window_turn_tool, 'desktop_gui').result()
        assert run._mimi_window_tool_guard is not None
        with pytest.raises(PermissionError, match='native_turn_ended'):
            pool.submit(gui.enforce_window_turn_tool, 'desktop_gui').result()
    lane.runtime.execute.assert_not_called()
