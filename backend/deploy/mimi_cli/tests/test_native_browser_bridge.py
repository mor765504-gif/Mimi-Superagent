import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from adapters.browser_runtime.engine import discover_executable
from deploy.mimi_cli.mimi_collaboration_features import OwnedBrowser
from deploy.mimi_cli.native_browser_bridge import mount, TOOL_NAME

_TEST_BROWSER_BIN = os.getenv('MIMI_TEST_CHROMIUM') or discover_executable()


@unittest.skipUnless(_TEST_BROWSER_BIN, 'real Chromium or EgoLite binary required')
class NativeBrowserBridgeTests(unittest.TestCase):
    def test_real_browser_registry_takeover_revocation_and_cleanup(self):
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
        browser = OwnedBrowser(lambda **scope: allowed[0] and current[0] == identity and scope == dict(principal='p',profile='q',session_id='s'), executable=_TEST_BROWSER_BIN)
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
                        return await browser.service._bindings[('p','q','s')]['bound'].engine._page.locator('h1').inner_text()
                    self.assertEqual(browser._run(read()),'TWO')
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
                    self.assertEqual(browser._run(read()),'TWO')
                    allowed[0]=False
                    self.assertEqual(dispatch(one.as_uri())['status'],'denied_or_unavailable')
                    allowed[0]=True; current[0]={'authenticated':True,'principal':'other','profile':'q'}
                    self.assertEqual(dispatch(one.as_uri())['status'],'denied_or_unavailable')
        finally:
            bridge.close(); browser.close()
        self.assertIsNone(registry.get_entry(TOOL_NAME))
        self.assertFalse(browser.thread.is_alive())
