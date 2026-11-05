import base64
import os
from pathlib import Path
import tempfile
import unittest

from deploy.mimi_cli.mimi_collaboration_features import OwnedBrowser, meeting_options
from adapters.browser_runtime.host import BrowserHostError


class MeetingOptionsTests(unittest.TestCase):
    def test_current_host_mapping_and_audio_port(self):
        class Owner:
            core = app = client = object()
            principal, profile = 'p', 'q'
        owner = Owner()
        result = meeting_options(owner)
        self.assertIs(result['enterprise_meetings']['client'], owner.client)
        self.assertEqual(result['enterprise_meetings']['selectors'], {('p', 'q'): 'live-owner'})
        self.assertNotIn('meeting_audio', result)
        with self.assertRaises(ValueError):
            meeting_options(owner, audio=object())


@unittest.skipUnless(os.getenv('MIMI_TEST_CHROMIUM'), 'set MIMI_TEST_CHROMIUM for real browser')
class ActualBrowserTests(unittest.TestCase):
    def test_owned_browser_render_input_and_cleanup(self):
        allowed = [True]
        browser = OwnedBrowser(lambda **scope: allowed[0] and scope == dict(principal='p', profile='q', session_id='s'),
                               executable=os.environ['MIMI_TEST_CHROMIUM'])
        self.addCleanup(browser.close)
        identity = dict(authenticated=True, principal='p', profile='q')
        with tempfile.TemporaryDirectory() as root:
            page = Path(root) / 'page.html'
            page.write_text('<h1>Local browser proof</h1><input id="x" style="position:absolute;left:40px;top:100px;width:240px;height:40px">')
            self.assertEqual(browser.call('context', {'session_id':'s'}, identity)['availability'], 'available')
            state = browser.call('open', {'session_id':'s'}, identity)
            browser.navigate('p', 'q', 's', page.as_uri())
            frame = browser.call('frame', {'handle':state['handle'], 'generation':1}, identity)
            self.assertTrue(base64.b64decode(frame['frame']['data_base64']).startswith(b'\x89PNG'))
            state = browser.call('takeover', {'handle':state['handle'], 'generation':1}, identity)
            h, g = state['handle'], state['generation']
            browser.call('input', dict(handle=h, generation=g, kind='click', x=100, y=120), identity)
            browser.call('input', dict(handle=h, generation=g, kind='key', key='A'), identity)
            async def read():
                engine = browser.service._bindings[('p','q','s')]['bound'].engine
                return await engine._page.locator('#x').input_value()
            self.assertEqual(browser._run(read()), 'A')
            state = browser.call('renew', dict(handle=h, generation=g), identity)
            state = browser.call('release', dict(handle=h, generation=g), identity)
            self.assertEqual(state['control'], 'agent')
            self.assertFalse(browser.call('disconnect', dict(handle=h, generation=state['generation']), identity)['released'])
            allowed[0] = False
            with self.assertRaises(BrowserHostError):
                browser.call('context', {'session_id':'s'}, identity)
        browser.close()
        self.assertFalse(browser.thread.is_alive())
