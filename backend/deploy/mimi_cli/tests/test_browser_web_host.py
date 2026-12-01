"""Focused ownership/handshake regressions with explicit test-only WPE fixtures."""
import asyncio
import base64
import threading
import unittest
from unittest.mock import patch

from adapters.browser_runtime.host import BrowserHostError
from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend
from deploy.mimi_cli.mimi_collaboration_features import OwnedBrowser


class BrowserWebHostTests(unittest.TestCase):
    identity = dict(authenticated=True, principal='p', profile='q')

    def make_browser(self, factory=InMemoryWPEBackend, **kwargs):
        self.allowed = True
        browser = OwnedBrowser(lambda **s: self.allowed and s['principal'] == 'p' and s['profile'] == 'q',
                               _backend_factory=factory, **kwargs)
        self.addCleanup(browser.close)
        return browser

    def test_context_prepares_real_binding_before_open_and_agent_actions(self):
        backend = InMemoryWPEBackend()
        browser = self.make_browser(lambda: backend)
        self.assertEqual(browser.call('context', {'session_id':'s'}, self.identity)['availability'], 'available')
        state = browser.call('open', {'session_id':'s'}, self.identity)
        self.assertEqual(sum(op == 'prepare' for op, _ in backend.calls), 1)
        binding = browser.service._bindings[('p', 'q', 's')]
        self.assertEqual(binding['environment'].kind, 'vm')
        self.assertEqual(binding['bound'].engine.transport_mode, 'wpe_native_vm')
        for op, payload in [('click', {'x':10, 'y':20}), ('key', {'key':'A'}), ('screenshot', {}), ('observe', {})]:
            if op in ('click', 'key'):
                _, observed = browser.exec_browser_action('p', 'q', 's', 'screenshot', {})
                payload = dict(payload, observation_id=observed['observation_id'])
            result, value = browser.exec_browser_action('p', 'q', 's', op, payload)
            self.assertEqual(result['outcome'], 'success')
            if op == 'screenshot':
                self.assertTrue(base64.b64decode(value['data_base64']).startswith(b'\x89PNG'))
        browser.call('takeover', dict(handle=state['handle'], generation=state['generation']), self.identity)
        with self.assertRaises(BrowserHostError):
            browser.exec_browser_action('p', 'q', 's', 'key', {'key':'B'})
        self.assertEqual(sum(op == 'key' for op, _ in backend.calls), 1)
        self.allowed = False
        with self.assertRaises(BrowserHostError):
            browser.exec_browser_action('p', 'q', 's', 'screenshot', {})
        self.allowed = True
        browser.close()
        self.assertTrue(backend.closed)
        self.assertFalse(browser.thread.is_alive())

    def test_completed_failed_prepare_can_retry_but_never_claims_available(self):
        class Broken(InMemoryWPEBackend):
            async def prepare(self, **kwargs):
                raise RuntimeError('transient')
        first, second = Broken(), InMemoryWPEBackend()
        attempts = iter([first, second])
        browser = self.make_browser(lambda: next(attempts))
        self.assertEqual(browser.call('context', {'session_id':'s'}, self.identity)['availability'], 'paused')
        self.assertTrue(first.closed)
        self.assertEqual(browser.call('context', {'session_id':'s'}, self.identity)['availability'], 'available')

    def test_pending_prepare_is_not_replayed_and_sessions_do_not_collide(self):
        gate = threading.Event()
        instances = []
        class Slow(InMemoryWPEBackend):
            async def prepare(self, **kwargs):
                while not gate.is_set():
                    await asyncio.sleep(.001)
                return await super().prepare(**kwargs)
        def factory():
            backend = Slow()
            instances.append(backend)
            return backend
        browser = self.make_browser(factory, timeout=.1)
        try:
            for _ in range(2):
                self.assertEqual(browser.call('context', {'session_id':'s'}, self.identity)['availability'], 'paused')
            self.assertEqual(len(instances), 1)
        finally:
            gate.set()
        self.assertEqual(browser.call('context', {'session_id':'s'}, self.identity)['availability'], 'available')
        self.assertEqual(browser.call('context', {'session_id':'t'}, self.identity)['availability'], 'available')
        paths = [b.calls[0][1]['profile_dir'] for b in instances]
        self.assertEqual(len(set(paths)), 2)

    def test_unknown_input_is_not_replayed(self):
        backend = InMemoryWPEBackend(fail_on_action='key')
        browser = self.make_browser(lambda: backend)
        _, observed = browser.exec_browser_action('p', 'q', 's', 'screenshot', {})
        for _ in range(2):
            with self.assertRaises(BrowserHostError):
                browser.exec_browser_action('p', 'q', 's', 'key', dict(key='A', observation_id=observed['observation_id']))
        self.assertEqual(sum(op == 'key' for op, _ in backend.calls), 1)

    def test_screenshot_fences_input_when_semantic_observation_is_unavailable(self):
        class NoAtspi(InMemoryWPEBackend):
            async def observe_tree(self):
                tree = await super().observe_tree()
                tree['atspi_available'] = False
                return tree
        backend = NoAtspi()
        browser = self.make_browser(lambda: backend)
        with self.assertRaises(BrowserHostError) as error:
            browser.exec_browser_action('p', 'q', 's', 'observe', {})
        self.assertEqual(error.exception.code, 'BROWSER_UNAVAILABLE')
        _, frame = browser.exec_browser_action('p', 'q', 's', 'screenshot', {})
        payload = dict(key='A', observation_id=frame['observation_id'])
        browser.exec_browser_action('p', 'q', 's', 'key', payload)
        with self.assertRaises(BrowserHostError) as stale:
            browser.exec_browser_action('p', 'q', 's', 'key', payload)
        self.assertEqual(stale.exception.code, 'BROWSER_STALE')
        self.assertEqual(sum(op == 'key' for op, _ in backend.calls), 1)

    def test_timed_out_input_remains_fenced_after_late_completion(self):
        gate = threading.Event()
        class SlowInput(InMemoryWPEBackend):
            async def key(self, key):
                self.calls.append(('pending_key', key))
                while not gate.is_set():
                    await asyncio.sleep(.001)
                return await super().key(key)
        backend = SlowInput()
        browser = self.make_browser(lambda: backend, timeout=.1)
        _, observed = browser.exec_browser_action('p', 'q', 's', 'screenshot', {})
        payload = dict(key='A', observation_id=observed['observation_id'])
        try:
            with self.assertRaises(BrowserHostError) as error:
                browser.exec_browser_action('p', 'q', 's', 'key', payload)
            self.assertEqual(error.exception.code, 'BROWSER_UNKNOWN')
        finally:
            gate.set()
        with self.assertRaises(BrowserHostError):
            browser.exec_browser_action('p', 'q', 's', 'key', payload)
        self.assertEqual(sum(op == 'pending_key' for op, _ in backend.calls), 1)
        with self.assertRaises(BrowserHostError):
            browser.close()
        self.assertTrue(backend.closed)
        self.assertFalse(browser.thread.is_alive())

    def test_default_uses_only_frozen_native_backend_and_validates_instance(self):
        for invalid in ('../guest', '-guest', 'guest;id', '', 'a/b'):
            with self.assertRaises(ValueError):
                OwnedBrowser(lambda **_: True, instance_name=invalid)
        with patch('adapters.browser_runtime.lima_webdriver.LimaWebDriverBackend', side_effect=RuntimeError('guest unavailable')) as backend:
            browser = OwnedBrowser(lambda **_: True, instance_name='mimi-wpe-web')
            self.addCleanup(browser.close)
            self.assertEqual(browser.call('context', {'session_id':'s'}, self.identity)['availability'], 'paused')
            backend.assert_called_once_with(instance_name='mimi-wpe-web')
            self.assertFalse(browser.service._bindings)

    def test_invalid_or_unauthorized_context_does_not_allocate(self):
        factory = unittest.mock.Mock(side_effect=AssertionError('must not allocate'))
        browser = self.make_browser(factory)
        for payload, identity in [({'session_id':'s', 'extra':1}, self.identity),
                                  ({'session_id':'s'}, dict(self.identity, principal='other'))]:
            with self.assertRaises(BrowserHostError):
                browser.call('context', payload, identity)
        factory.assert_not_called()
