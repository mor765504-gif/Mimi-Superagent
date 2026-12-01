import importlib.util
import json
import sys
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend
from deploy.mimi_cli.mimi_collaboration_features import OwnedBrowser
from deploy.mimi_cli.native_browser_bridge import mount, TOOL_NAME


@contextmanager
def checked_in_registry():
    """Bind only the registry import seam; preserve unrelated module-cache changes."""
    repo = Path(__file__).resolve().parents[3]
    native = repo / 'frontend/tests/features/routines_guard/repair3/native'
    paths = [str(native), str(repo / 'deploy/hermes/plugins'), str(repo / 'deploy/hermes')]
    missing = object()
    previous = {name: sys.modules.get(name, missing) for name in ('tools', 'tools.registry')}
    package = ModuleType('tools')
    package.__path__ = [str(native / 'tools')]
    spec = importlib.util.spec_from_file_location('tools.registry', native / 'tools/registry.py')
    module = importlib.util.module_from_spec(spec)
    sys.path[:0] = paths
    sys.modules.update({'tools': package, 'tools.registry': module})
    try:
        spec.loader.exec_module(module)
        package.registry = module
        yield module.registry
    finally:
        for name, value in previous.items():
            if value is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value
        for path in paths:
            sys.path.remove(path)


class RegistryIsolationTests(unittest.TestCase):
    def test_checked_in_registry_restores_conflicting_modules_without_cache_reset(self):
        tools, registry, unrelated = (ModuleType(name) for name in
                                      ('tools', 'tools.registry', '_browser_registry_regression'))
        names = ('tools', 'tools.registry', unrelated.__name__)
        missing = object()
        previous = {name: sys.modules.get(name, missing) for name in names}
        before_path = list(sys.path)
        try:
            sys.modules.update({'tools': tools, 'tools.registry': registry})
            with checked_in_registry() as actual:
                from tools.registry import registry as imported
                self.assertIs(actual, imported)
                self.assertEqual(Path(sys.modules['tools.registry'].__file__).resolve(),
                    Path(__file__).resolve().parents[3] /
                    'frontend/tests/features/routines_guard/repair3/native/tools/registry.py')
                sys.modules[unrelated.__name__] = unrelated
            self.assertIs(sys.modules['tools'], tools)
            self.assertIs(sys.modules['tools.registry'], registry)
            self.assertIs(sys.modules[unrelated.__name__], unrelated)
            self.assertEqual(sys.path, before_path)
            # Failed contexts must restore both an absent entry and an explicit
            # None cache sentinel without resetting modules imported by the test.
            sys.modules['tools'] = None
            sys.modules.pop('tools.registry')
            with self.assertRaisesRegex(RuntimeError, 'scope failure'):
                with checked_in_registry():
                    raise RuntimeError('scope failure')
            self.assertIsNone(sys.modules['tools'])
            self.assertNotIn('tools.registry', sys.modules)
            self.assertIs(sys.modules[unrelated.__name__], unrelated)
            self.assertEqual(sys.path, before_path)
        finally:
            for name, value in previous.items():
                if value is missing:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = value


class NativeBrowserBridgeTests(unittest.TestCase):
    """Owned WPE host authority/closure with an explicit in-memory backend fixture."""

    def setUp(self):
        self.enterContext(checked_in_registry())

    def test_wpe_registry_takeover_revocation_and_cleanup(self):
        from tools.registry import registry
        from mimi_orchestration.gateway import gateway_turn
        identity = {'authenticated':True, 'principal':'p', 'profile':'q'}
        current = [dict(identity)]
        allowed = [True]
        descriptor = {'effective_native_sid':'s', 'generation':1}
        route = {'native_sid':'s', 'state':'active', 'available':True, 'revision':1}
        class Profiles:
            def call(self, auth, operation, sid):
                if not allowed[0] or auth != current[0] or sid != 's':
                    raise PermissionError('revoked')
                return dict(route)
        app = SimpleNamespace(services={'ui26.identity_for':lambda _:current[0], 'mimi_profiles':Profiles()})
        backend = InMemoryWPEBackend()
        browser = OwnedBrowser(lambda **scope: allowed[0] and current[0] == identity and scope == dict(principal='p',profile='q',session_id='s'), _backend_factory=lambda: backend)
        app.services['browser_runtime'] = browser
        service = SimpleNamespace(closed=False)
        runner = SimpleNamespace(_mimi_orchestration=service)
        kernel = SimpleNamespace(runner=runner)
        turn = SimpleNamespace(ui26_turn_ref={'scope':('p','q'),'operation_id':'test'},session_id='s')
        agent = SimpleNamespace(session_id='s')
        bridge = mount(app,kernel)
        try:
            def validate(_runner, _ref):
                if not allowed[0]: raise PermissionError('revoked')
                return dict(descriptor)
            with tempfile.TemporaryDirectory() as root, patch('ui26_native_turn.validate_ref', side_effect=validate):
                one = Path(root)/'one.html'; one.write_text('<h1>ONE</h1>')
                two = Path(root)/'two.html'; two.write_text('<h1>TWO</h1>')
                def dispatch(url): return json.loads(registry.dispatch(TOOL_NAME, {'url':url}))
                self.assertEqual(dispatch(one.as_uri())['status'],'denied_or_unavailable')
                with gateway_turn(runner,turn,agent):
                    self.assertEqual(dispatch(one.as_uri())['status'],'ok')
                    state=browser.call('open',{'session_id':'s'},identity)
                    state=browser.call('takeover',{'handle':state['handle'],'generation':state['generation']},identity)
                    self.assertEqual(state['control'],'self')
                    self.assertEqual(dispatch(two.as_uri())['status'],'denied_or_unavailable')
                    state=browser.call('release',{'handle':state['handle'],'generation':state['generation']},identity)
                    self.assertEqual(dispatch(two.as_uri())['status'],'ok')
                    async def read():
                        return await browser.service._bindings[('p','q','s')]['bound'].engine.current_url()
                    self.assertEqual(browser._run(read()), two.as_uri())
                    route['native_sid']='new-session'
                    self.assertEqual(dispatch(one.as_uri())['status'],'denied_or_unavailable')
                    route['native_sid']='s'
                    # Change identity during owner-loop authority validation, after
                    # the initial turn binding but before the browser effect.
                    validations = [0]
                    def flip_identity(_runner, _ref):
                        validations[0] += 1
                        if validations[0] == 2:
                            current[0]={'authenticated':True,'principal':'other','profile':'q'}
                        return dict(descriptor)
                    with patch('ui26_native_turn.validate_ref', side_effect=flip_identity):
                        self.assertEqual(dispatch(one.as_uri())['status'],'denied_or_unavailable')
                    current[0]=dict(identity)
                    self.assertEqual(browser._run(read()), two.as_uri())
                    allowed[0]=False
                    self.assertEqual(dispatch(one.as_uri())['status'],'denied_or_unavailable')
                    allowed[0]=True; current[0]={'authenticated':True,'principal':'other','profile':'q'}
                    self.assertEqual(dispatch(one.as_uri())['status'],'denied_or_unavailable')
        finally:
            bridge.close(); browser.close()
        self.assertIsNone(registry.get_entry(TOOL_NAME))
        self.assertFalse(browser.thread.is_alive())
        self.assertTrue(backend.closed)


class NativeBrowserActionLoopTests(unittest.TestCase):
    """Registry -> gateway turn -> host authority with an explicit semantic fixture."""

    def setUp(self):
        import asyncio
        import threading
        self.enterContext(checked_in_registry())
        from assisthub_core import enterprise_contracts as cb
        from adapters.browser_runtime.engine import BoundBrowserSession
        from adapters.browser_runtime.host import BrowserHostService
        from adapters.browser_runtime.takeover import AtomicSessionAuthority
        from adapters.browser_runtime.tests.test_web_agent_browser_actions import SemanticEngineFixture, reference
        self.asyncio = asyncio
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.allowed = True
        self.identity = {'authenticated': True, 'principal': 'p', 'profile': 'q'}
        self.descriptor = {'effective_native_sid': 's', 'generation': 1}
        self.route = {'native_sid': 's', 'state': 'active', 'available': True}
        self.engine = SemanticEngineFixture()
        ref = reference()
        self.authority = AtomicSessionAuthority(ref, self.engine, cb.validate_cb_operational_request,
            cb.validate_cb_result, cb.CB_VERSION)
        bound = BoundBrowserSession(self.engine, self.authority, ref,
            cb.validate_cb_operational_request, cb.validate_cb_result)
        self.service = BrowserHostService(self.loop, lambda **kw: self.allowed)
        self.run_owner(self.service.register(principal='p', profile='q', session_id='s',
            reference=ref, bound=bound, authority=self.authority,
            viewport={'width': 100, 'height': 100}, close_callback=self.engine.close))
        outer = self

        class BrowserFixture:
            service = outer.service
            call = service.call

            def exec_browser_action(self, principal, profile, session_id, operation, payload):
                async def perform():
                    current = await outer.authority.query()
                    return await self.service.agent_call(principal=principal, profile=profile,
                        session_id=session_id, reference=current['session'], operation=operation, payload=payload)
                return outer.run_owner(perform())

        class Profiles:
            def call(self, identity, operation, sid):
                if not outer.allowed or identity != outer.identity or sid != 's':
                    raise PermissionError('revoked')
                return dict(outer.route)

        self.browser = BrowserFixture()
        self.app = SimpleNamespace(services={'browser_runtime': self.browser,
            'ui26.identity_for': lambda _: dict(self.identity), 'mimi_profiles': Profiles()})
        gateway = SimpleNamespace(closed=False)
        class NativeAuthorityFixture:
            def call(self, scope, operation, *, operation_id):
                if scope not in (('p', 'q'), ['p', 'q']) or operation != 'validate' or operation_id != 'fixture':
                    raise PermissionError('invalid_reference')
                return outer.validate(None, None)
        self.runner = SimpleNamespace(_mimi_orchestration=gateway,
                                      _ui26_native_client=NativeAuthorityFixture())
        self.turn = SimpleNamespace(ui26_turn_ref={'scope': ('p', 'q'), 'operation_id': 'fixture'}, session_id='s')
        self.agent = SimpleNamespace(session_id='s')
        self.bridge = mount(self.app, SimpleNamespace(runner=self.runner))

    def validate(self, runner, ref):
        if not self.allowed:
            raise PermissionError('revoked')
        return dict(self.descriptor)

    def run_owner(self, awaitable):
        return self.asyncio.run_coroutine_threadsafe(awaitable, self.loop).result(3)

    def tearDown(self):
        self.bridge.close()
        self.run_owner(self.service.shutdown())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(3)
        self.loop.close()

    def dispatch(self, args):
        from tools.registry import registry
        return json.loads(registry.dispatch(TOOL_NAME, args))

    def test_turn_bound_navigate_observe_click_and_key_loop(self):
        from mimi_orchestration.gateway import gateway_turn
        self.assertEqual(self.dispatch({'operation': 'observe'})['status'], 'denied_or_unavailable')
        with gateway_turn(self.runner, self.turn, self.agent):
            self.assertEqual(self.dispatch({'url': 'https://example.test/'})['status'], 'ok')
            observed = self.dispatch({'operation': 'observe'})
            self.assertEqual(observed['status'], 'ok')
            self.assertNotIn('private-', str(observed))
            token = observed['observation']['observation_id']
            self.assertEqual(self.dispatch({'operation': 'click', 'x': 20, 'y': 30,
                'observation_id': token})['status'], 'ok')
            self.assertEqual(self.dispatch({'operation': 'key', 'key': 'Enter',
                'observation_id': token})['status'], 'denied_or_unavailable')
            token = self.dispatch({'operation': 'observe'})['observation']['observation_id']
            self.assertEqual(self.dispatch({'operation': 'key', 'key': 'Enter',
                'observation_id': token})['status'], 'ok')
        self.assertEqual(self.engine.calls[-1], ('key', 'Enter'))

    def test_revocation_session_change_takeover_and_invalid_model_fields(self):
        from mimi_orchestration.gateway import gateway_turn
        with gateway_turn(self.runner, self.turn, self.agent):
            for args in ({'operation': 'observe', 'session_id': 'other'},
                         {'operation': 'evaluate', 'script': '1'},
                         {'operation': 'click', 'x': 1, 'y': 1}):
                self.assertEqual(self.dispatch(args)['status'], 'denied_or_unavailable')
            self.route['native_sid'] = 'other'
            self.assertEqual(self.dispatch({'operation': 'observe'})['status'], 'denied_or_unavailable')
            self.route['native_sid'] = 's'
            self.allowed = False
            self.assertEqual(self.dispatch({'operation': 'observe'})['status'], 'denied_or_unavailable')
            self.allowed = True
            self.bridge.request_user_takeover(session_id='s')
            self.assertEqual(self.dispatch({'operation': 'observe'})['status'], 'handoff_required')
        self.assertEqual(self.engine.calls, [])

    def test_owner_loop_call_is_denied_without_deadlock(self):
        async def perform():
            return self.bridge._handle({'operation': 'observe'})
        self.assertEqual(json.loads(self.run_owner(perform()))['status'], 'denied_or_unavailable')

    def test_owner_guard_revalidates_gateway_and_native_approval(self):
        from mimi_orchestration.gateway import gateway_turn
        calls = [0]
        original = self.validate
        def revoke(runner, ref):
            calls[0] += 1
            if calls[0] == 2:
                self.allowed = False
            return original(runner, ref)
        with gateway_turn(self.runner, self.turn, self.agent):
            self.validate = revoke
            self.assertEqual(self.dispatch({'operation': 'observe'})['status'], 'denied_or_unavailable')
        self.assertGreaterEqual(calls[0], 2)
        self.assertEqual(self.engine.calls, [])
