"""Authorization regressions using a declared semantic engine fixture, no browser launch."""
import asyncio
from copy import deepcopy
import unittest

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService, BrowserHostError
from adapters.browser_runtime.perception import normalize_atspi_tree
from adapters.browser_runtime.takeover import AtomicSessionAuthority


class SemanticEngineFixture:
    scene_generation = 1
    window_generation = 1
    commit_status = 'CONFIRMED'

    def __init__(self):
        self.calls = []
        self.on_observe = lambda: None
        self.snapshot_session = 's'
        self.available = True
        self.observation_source = None

    async def observe_perception(self, *, include_frame):
        self.calls.append(('observe', include_frame))
        self.on_observe()
        return normalize_atspi_tree([
            {'role': 'button', 'label': 'Continue', 'bounds': [10, 20, 50, 25]},
            {'role': 'password', 'label': 'private-label', 'value': 'private-value'},
        ], session_id=self.snapshot_session, environment_id=None,
            scene_generation=self.scene_generation, window_generation=self.window_generation,
            atspi_available=self.available, observation_source=self.observation_source)

    async def navigate(self, url):
        self.calls.append(('navigate', url))
        self.scene_generation += 1

    async def click(self, x, y):
        self.calls.append(('click', x, y))

    async def key(self, key):
        self.calls.append(('key', key))

    async def close(self):
        pass


def reference(seed=1):
    token = lambda n: 'opaque:' + format(n, '032x')
    return dict(customer_domain=token(seed), identity=token(seed+1),
                profile_ref=token(seed+2), runtime_instance=token(seed+3),
                generation=1, control_owner=token(seed+1))


class WebAgentBrowserActionsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.allowed = True
        self.now = 0
        self.engine = SemanticEngineFixture()
        self.ref = reference()
        self.authority = AtomicSessionAuthority(self.ref, self.engine,
            cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
        self.bound = BoundBrowserSession(self.engine, self.authority, self.ref,
            cb.validate_cb_operational_request, cb.validate_cb_result)
        self.host = BrowserHostService(asyncio.get_running_loop(), lambda **kw: self.allowed,
                                       clock=lambda: self.now)
        await self.host.register(principal='p', profile='q', session_id='s', reference=self.ref,
            bound=self.bound, authority=self.authority, viewport={'width': 100, 'height': 100},
            close_callback=self.engine.close)

    async def action(self, operation, payload=None, **kwargs):
        args = dict(principal='p', profile='q', session_id='s', reference=self.ref,
                    operation=operation, payload=payload or {})
        args.update(kwargs)
        return await self.host.agent_call(**args)

    async def assert_code(self, code, operation, payload=None, **kwargs):
        with self.assertRaises(BrowserHostError) as caught:
            await self.action(operation, payload, **kwargs)
        self.assertEqual(caught.exception.code, code)

    async def observe(self):
        result, value = await self.action('observe')
        self.assertEqual(result['request']['operation'], 'observe')
        return value['observation_id']

    async def test_observe_redaction_and_single_use_click_key(self):
        _, value = await self.action('observe')
        self.assertNotIn('private-', str(value))
        self.assertEqual(value['elements'][0]['bounds'], [10, 20, 50, 25])
        token = value['observation_id']
        result, _ = await self.action('click', {'x': 20, 'y': 30, 'observation_id': token})
        self.assertEqual(result['request']['operation'], 'input')
        await self.assert_code('BROWSER_STALE', 'key', {'key': 'Enter', 'observation_id': token})
        token = await self.observe()
        await self.action('key', {'key': 'Enter', 'observation_id': token})
        self.assertEqual(self.engine.calls[-1], ('key', 'Enter'))
        self.assertNotIn(('observe', True), self.engine.calls)

    async def test_webdriver_dom_without_atspi_accepts_observation_and_fences_input(self):
        # Declared semantic fixture matching the real WPE WebDriver DOM source
        # contract; this test does not launch or claim a real guest observation.
        self.engine.available = False
        self.engine.observation_source = 'webdriver-dom'
        _, value = await self.action('observe')
        self.assertEqual(value['observation_source'], 'webdriver-dom')
        self.assertNotIn('private-', str(value))
        payload = dict(x=20, y=30, observation_id=value['observation_id'])
        await self.action('click', payload)
        self.assertEqual(self.engine.calls[-1], ('click', 20, 30))
        await self.assert_code('BROWSER_STALE', 'click', payload)

    async def test_without_atspi_missing_unknown_or_invalid_source_is_rejected(self):
        self.engine.available = False
        for source in (None, '', 'unknown', 'at-spi', 'WebDriver-DOM', True, 1, {}, []):
            with self.subTest(source=source):
                self.engine.observation_source = source
                await self.assert_code('BROWSER_UNAVAILABLE', 'observe')
        self.assertFalse(any(call[0] in ('click', 'key') for call in self.engine.calls))

    async def test_stale_scene_expiry_navigation_and_foreign_session(self):
        token = await self.observe()
        self.engine.scene_generation += 1
        await self.assert_code('BROWSER_STALE', 'click', {'x': 1, 'y': 1, 'observation_id': token})
        token = await self.observe()
        self.now = 31
        await self.assert_code('BROWSER_STALE', 'key', {'key': 'Enter', 'observation_id': token})
        token = await self.observe()
        await self.action('navigate', {'url': 'https://example.test/'})
        await self.assert_code('BROWSER_STALE', 'key', {'key': 'Enter', 'observation_id': token})
        await self.assert_code('BROWSER_UNAVAILABLE', 'observe', session_id='other')
        bad = deepcopy(self.ref); bad['generation'] += 1
        await self.assert_code('BROWSER_STALE', 'observe', reference=bad)

    async def test_takeover_revocation_unknown_and_environment_mismatch(self):
        self.allowed = False
        await self.assert_code('BROWSER_DENIED', 'observe')
        self.allowed = True
        await self.assert_code('ENVIRONMENT_MISMATCH', 'observe', environment_id='other')
        self.host._bindings[('p', 'q', 's')]['uncertain'].set()
        await self.assert_code('BROWSER_UNKNOWN', 'observe')
        self.host._bindings[('p', 'q', 's')]['uncertain'].clear()
        result = await self.bound.takeover('opaque:' + 'f'*32, self.ref)
        self.ref = result['session']
        await self.assert_code('BROWSER_DENIED', 'observe')
        self.assertEqual(self.engine.calls, [])

    async def test_handoff_and_revocation_during_observation_hide_result(self):
        self.engine.on_observe = lambda: setattr(self, 'allowed', False)
        await self.assert_code('BROWSER_DENIED', 'observe')
        self.allowed = True
        self.engine.on_observe = lambda: self.host.handoffs.request_handoff(
            session_id='s', reason='manual', target_url='https://example.test/')
        await self.assert_code('HANDOFF_REQUIRED', 'observe')
        before = len(self.engine.calls)
        await self.assert_code('HANDOFF_REQUIRED', 'observe')
        self.assertEqual(len(self.engine.calls), before)

    async def test_unavailable_observation_no_fallback_and_narrow_input(self):
        self.engine.available = False
        await self.assert_code('BROWSER_UNAVAILABLE', 'observe')
        self.engine.available = True
        self.engine.snapshot_session = 'other'
        await self.assert_code('BROWSER_UNAVAILABLE', 'observe')
        self.engine.snapshot_session = 's'
        token = await self.observe()
        for x in (True, float('nan'), -1, 100):
            await self.assert_code('BROWSER_BAD_REQUEST', 'click', {'x': x, 'y': 1, 'observation_id': token})
        await self.assert_code('BROWSER_BAD_REQUEST', 'navigate', {'url': 'javascript:alert(1)'})
        await self.assert_code('BROWSER_BAD_REQUEST', 'evaluate', {'script': '1'})
        self.assertFalse(any(c[0] in ('click', 'navigate') for c in self.engine.calls))
