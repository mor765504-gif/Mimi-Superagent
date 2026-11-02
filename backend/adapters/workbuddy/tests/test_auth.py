import concurrent.futures
from dataclasses import replace
import os
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
from .fakes import (Clock, StateStore, TokenStore, Transport, binding, callback, setup,
                    approved, SECRET, ACCESS, REFRESH)


class AuthTests(unittest.TestCase):
    def api(self):
        from adapters.workbuddy import auth
        return auth

    def begin(self, bind=None, **kwargs):
        auth = self.api()
        self.clock, self.states, self.transport, self.tokens = Clock(), StateStore(), Transport(), TokenStore()
        self.bind = bind or binding()
        return auth.begin_authorization(self.bind, state_store=self.states, clock=self.clock,
                                        rng=lambda n: bytes(range(n)), **kwargs)

    def finish(self, url):
        return self.api().complete_authorization(self.bind, url, state_store=self.states,
            transport=self.transport, token_store=self.tokens, secret_reader=lambda ref: SECRET, clock=self.clock)

    def test_state_missing_mismatch_expired_and_replay(self):
        for mode in ('missing', 'mismatch', 'expired', 'replay'):
            with self.subTest(mode=mode):
                req = self.begin()
                if mode == 'expired':
                    self.clock.now += 601
                if mode == 'replay':
                    self.transport.replies[self.bind.token_url] = dict(access_token=ACCESS, refresh_token=REFRESH,
                        scope=self.api().SCOPE_READ, expires_in=300)
                    self.assertEqual(self.finish(callback(req)).status, 'ok')
                    self.transport.calls.clear()
                url = callback(req)
                if mode == 'missing':
                    url = self.bind.redirect_uri + '?code=synthetic-code'
                if mode == 'mismatch':
                    url = callback(req, state='different-state')
                self.assertEqual(self.finish(url).status, 'needs_authorization')
                self.assertEqual(self.transport.count('token'), 0)

    def test_redirect_each_component(self):
        for redirect in ('http://callback.invalid:9443/oauth', 'https://other.invalid:9443/oauth',
                         'https://callback.invalid:9444/oauth', 'https://callback.invalid:9443/other'):
            with self.subTest(redirect=redirect):
                req = self.begin()
                url = redirect + '?' + urlsplit(callback(req)).query
                self.assertEqual(self.finish(url).status, 'needs_authorization')
                self.assertEqual(self.transport.count('token'), 0)

    def test_minimal_scope_and_separate_upgrade(self):
        req = self.begin()
        query = parse_qs(urlsplit(req.url).query)
        self.assertEqual(query['scope'], [self.api().SCOPE_READ])
        self.assertGreaterEqual(len(req.state), 43)
        with self.assertRaises(ValueError):
            self.begin(scopes=(self.api().SCOPE_INVOKE,))
        req = self.begin(scopes=(self.api().SCOPE_INVOKE,), allow_invokable=True)
        self.assertEqual(parse_qs(urlsplit(req.url).query)['scope'], [self.api().SCOPE_INVOKE])
        with self.assertRaises(ValueError):
            self.begin(scopes=(self.api().SCOPE_READ, self.api().SCOPE_INVOKE), allow_invokable=True)

    def test_invokable_does_not_grant_read(self):
        _, transport, _, _, client, *_ = setup(scopes=(self.api().SCOPE_INVOKE,))
        self.assertEqual(client.get_assistant_status().status, 'needs_authorization')
        self.assertEqual(transport.calls, [])

    def test_read_does_not_grant_send(self):
        _, transport, _, _, _, port, _, _, actions = setup(scopes=(self.api().SCOPE_READ,))
        req = approved(port)
        result = actions.send_message(req, '整理复制件', target='synthetic-assistant', workdir_ref='synthetic-test-dir')
        self.assertEqual(result.status, 'needs_authorization')
        self.assertEqual(transport.calls, [])

    def test_expiry_from_response_and_unknown(self):
        for duration in (None, 120):
            req = self.begin()
            reply = dict(access_token=ACCESS, refresh_token=REFRESH, scope=self.api().SCOPE_READ + ' extra.scope')
            if duration is not None:
                reply['expires_in'] = duration
            self.transport.replies[self.bind.token_url] = reply
            self.assertEqual(self.finish(callback(req)).status, 'ok')
            self.assertEqual(self.tokens.token.expires_at, None if duration is None else self.clock.now + duration)
            self.assertIn('extra.scope', self.tokens.token.granted_scopes)

    def test_eight_refresh_callers_single_request_and_rotation_saved(self):
        clock, transport, tokens, manager, *_ = setup(expires_at=999)
        barrier = threading.Barrier(8)
        transport.replies[binding().token_url] = dict(zip(('access_token', 'refresh_token', 'expires_in', 'scope'),
                 ('new-synthetic-access', 'new-synthetic-refresh', 600, self.api().SCOPE_READ)))
        transport.hook = lambda url, data: time.sleep(0.02)
        def call():
            barrier.wait()
            value = manager.access_token(self.api().SCOPE_READ)
            self.assertEqual(tokens.token.refresh_token, 'new-synthetic-refresh')
            return value
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(list(pool.map(lambda _: call(), range(8))), ['new-synthetic-access'] * 8)
        self.assertEqual(transport.count('token'), 1)
        self.assertEqual(len(tokens.writes), 1)

    def test_invalid_grant_once_no_retry(self):
        _, transport, _, _, client, *_ = setup(expires_at=999)
        transport.replies[binding().token_url] = dict(error='invalid_grant')
        for _ in range(3):
            self.assertEqual(client.get_assistant_status().status, 'needs_authorization')
        self.assertEqual(transport.count('token'), 1)

    def test_invalid_grant_http400_persisted_across_managers(self):
        from adapters.workbuddy.client import TransportResponse, WorkBuddyClient
        _, transport, tokens, manager, client, *_ = setup(expires_at=999)
        transport.replies[binding().token_url] = TransportResponse(400, {'error': 'invalid_grant'})
        for _ in range(3):
            self.assertEqual(client.get_assistant_status().status, 'needs_authorization')
        restarted = self.api().TokenManager(manager.binding, transport=transport, token_store=tokens,
                                           secret_reader=lambda ref: SECRET, clock=Clock())
        restarted_client = WorkBuddyClient(manager.binding, token_manager=restarted, transport=transport)
        self.assertEqual(restarted_client.get_assistant_status().status, 'needs_authorization')
        self.assertEqual(transport.count('token'), 1)

    def test_two_managers_share_store_refresh_lock(self):
        clock, transport, tokens, manager, *_ = setup(expires_at=999)
        second = self.api().TokenManager(manager.binding, transport=transport, token_store=tokens,
                                         secret_reader=lambda ref: SECRET, clock=clock)
        transport.replies[binding().token_url] = dict(zip(('access_token', 'refresh_token', 'expires_in', 'scope'),
                 ('new-synthetic-access', 'new-synthetic-refresh', 600, self.api().SCOPE_READ)))
        transport.hook = lambda url, data: time.sleep(0.02)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(lambda n: (manager if n % 2 else second).access_token(self.api().SCOPE_READ), range(8)))
        self.assertEqual(values, ['new-synthetic-access'] * 8)
        self.assertEqual(transport.count('token'), 1)

    def test_callback_missing_granted_scope_does_not_assume_read(self):
        req = self.begin()
        self.transport.replies[self.bind.token_url] = dict(access_token=ACCESS, refresh_token=REFRESH)
        self.assertEqual(self.finish(callback(req)).status, 'ok')
        self.assertEqual(self.tokens.token.granted_scopes, frozenset())

    def test_insufficient_randomness_rejected_before_state_persistence(self):
        with self.assertRaises(ValueError):
            self.api().begin_authorization(binding(), state_store=StateStore(), clock=Clock(), rng=lambda n: b'short')

    def test_redirect_unconfigured_disables_client(self):
        from adapters.workbuddy.client import WorkBuddyClient
        clock, transport, tokens, _, *_ = setup()
        bind = binding(redirect_uri='')
        manager = self.api().TokenManager(bind, transport=transport, token_store=tokens,
                                         secret_reader=lambda ref: SECRET, clock=clock)
        client = WorkBuddyClient(bind, token_manager=manager, transport=transport)
        self.assertEqual(client.get_assistant_status().status, 'unavailable')
        self.assertEqual(transport.calls, [])

    def test_no_secret_in_repr_exceptions_or_result_and_no_desktop_token(self):
        _, transport, tokens, manager, client, *_ = setup()
        transport.replies['https://synthetic.invalid/status'] = dict(value='online', access_token=ACCESS,
                                                                    nested={'anything': REFRESH})
        with patch.dict(os.environ, {'WORKBUDDY_DESKTOP_TOKEN': 'synthetic-desktop-token'}):
            result = client.get_assistant_status()
        shown = repr((binding(), manager, client, tokens.token, result.to_dict()))
        for secret in (SECRET, ACCESS, REFRESH, 'synthetic-desktop-token'):
            self.assertNotIn(secret, shown)
        self.assertEqual(transport.calls[-1][2]['Authorization'], 'Bearer ' + ACCESS)
        transport.replies['https://synthetic.invalid/status'] = RuntimeError(SECRET + ACCESS)
        result = client.get_assistant_status()
        self.assertNotIn(SECRET, str(result.to_dict()))
        with self.assertRaises(self.api().AuthorizationError) as caught:
            manager.access_token('extra.scope')
        self.assertNotIn(ACCESS, str(caught.exception))

    def test_oauth_error_pkce_and_binding_disabled(self):
        req = self.begin()
        self.assertEqual(self.finish(callback(req, error='access_denied')).status, 'needs_authorization')
        self.assertEqual(self.transport.calls, [])
        req = self.begin(binding(pkce_supported=True))
        query = parse_qs(urlsplit(req.url).query)
        self.assertEqual(query['code_challenge_method'], ['S256'])
        self.assertIn('code_challenge', query)
        with self.assertRaises(ValueError):
            self.begin(binding(redirect_uri=''))

    def test_duplicate_state_and_binding_change_rejected(self):
        req = self.begin()
        self.assertEqual(self.finish(callback(req) + '&state=second').status, 'needs_authorization')
        self.assertEqual(self.transport.calls, [])
        req = self.begin()
        self.bind = replace(self.bind, client_id='different-client')
        self.assertEqual(self.finish(callback(req)).status, 'needs_authorization')
        self.assertEqual(self.transport.calls, [])
