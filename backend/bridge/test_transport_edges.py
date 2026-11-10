"""Offline regression fixtures at the real opener and Responses boundary."""
import io
import json
import os
import sqlite3
import sys
import unittest
import urllib.error
import urllib.request
import urllib.response
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent / 'core'))
import ai_transport
import deepseek_bridge


def request(path='/responses'):
    return urllib.request.Request('https://api.openai.com/v1' + path,
                                  data=b'{"model":"logical-role","input":"fixture"}')


def chat(**fields):
    return {'id': 'fixture', 'model': 'reported-model',
            'choices': [{'finish_reason': 'stop', 'message': {'content': '{}'}}], **fields}


class BridgeEdges(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            'ASSISTHUB_AI_BACKEND': 'deepseek', 'DEEPSEEK_API_KEY': 'fixture',
            'DEEPSEEK_BASE_URL': 'https://api.deepseek.com', 'DEEPSEEK_MODEL': 'deepseek-flash',
            'OPENAI_BASE_URL': 'https://api.openai.com',
            'ASSISTHUB_AI_PROXY_REQUIRED': 'true',
            'ASSISTHUB_AI_PROXY_URL': 'http://fixture-user:fixture-pass@127.0.0.1:9',
            'NO_PROXY': '*', 'no_proxy': '*',
        })
        env.start()
        self.addCleanup(env.stop)
        # Any accidental escape from the fixture fails before a network send.
        network = patch('socket.socket.connect', side_effect=AssertionError('network forbidden'))
        network.start()
        self.addCleanup(network.stop)

    def test_actual_opener_routes_bridge_through_required_proxy_despite_no_proxy(self):
        seen = []
        def https_open(handler, req):
            seen.append(req)
            headers = Message()
            response = urllib.response.addinfourl(io.BytesIO(json.dumps(chat()).encode()),
                                                 headers, req.full_url, 200)
            response.msg = 'OK'
            return response
        original_global = urllib.request._opener
        with patch.object(urllib.request.HTTPSHandler, 'https_open', https_open), \
                patch.object(urllib.request, 'install_opener') as install:
            opener = ai_transport.ModelOpener()
            self.assertIs(opener.bridge._opener.__self__, opener.opener)
            result = json.load(opener.open(request(), timeout=.25))
            install.assert_not_called()
        self.assertIs(urllib.request._opener, original_global)
        self.assertEqual(len(seen), 1)
        req = seen[0]
        self.assertEqual(req.host, '127.0.0.1:9')
        self.assertEqual(req._tunnel_host, 'api.deepseek.com')
        self.assertTrue(req.get_header('Proxy-authorization').startswith('Basic '))
        self.assertEqual(req.get_header('Authorization'), 'Bearer fixture')
        self.assertGreater(req.timeout, 0)
        self.assertLessEqual(req.timeout, .25)
        self.assertEqual(result['model'], 'logical-role')
        self.assertEqual(result['provider_model_alias'], 'reported-model')

    def test_proxy_failure_has_one_attempt_and_no_direct_fallback(self):
        seen = []
        def fail(handler, req):
            seen.append((req.host, req._tunnel_host))
            raise urllib.error.URLError('fixture proxy failed')
        with patch.object(urllib.request.HTTPSHandler, 'https_open', fail):
            with self.assertRaises(urllib.error.URLError):
                ai_transport.ModelOpener().open(request())
        self.assertEqual(seen, [('127.0.0.1:9', 'api.deepseek.com')])

    def test_required_proxy_missing_or_invalid_rejected_for_both_entry_points(self):
        for proxy in ('', 'socks5://127.0.0.1:9', 'http://missing-port'):
            for factory in (ai_transport.ModelOpener, deepseek_bridge.DeepSeekBridge):
                with self.subTest(proxy=proxy, factory=factory), \
                        patch.dict(os.environ, {'ASSISTHUB_AI_PROXY_URL': proxy}):
                    with self.assertRaises(RuntimeError):
                        factory()

    def test_direct_bridge_construction_uses_same_policy(self):
        bridge = deepseek_bridge.bridge_from_env()
        self.assertTrue(any(isinstance(h, ai_transport.ExplicitConnectProxy)
                            for h in bridge._opener.__self__.handlers))

    def test_no_ambient_proxy_without_explicit_configuration(self):
        with patch.dict(os.environ, {'ASSISTHUB_AI_PROXY_REQUIRED': 'false',
                                    'ASSISTHUB_AI_PROXY_URL': '', 'HTTPS_PROXY': 'http://ambient:9'}):
            opener = ai_transport.ModelOpener()
            self.assertFalse(any(isinstance(h, urllib.request.ProxyHandler) and h.proxies
                                 for h in opener.opener.handlers))

    def test_redirect_is_rejected_at_actual_opener(self):
        seen = []
        def redirect(handler, req):
            seen.append(req.full_url)
            headers = Message()
            headers['Location'] = 'https://other.invalid/'
            response = urllib.response.addinfourl(io.BytesIO(b''), headers, req.full_url, 302)
            response.msg = 'Found'
            return response
        with patch.object(urllib.request.HTTPSHandler, 'https_open', redirect):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                ai_transport.ModelOpener().open(request())
        self.assertEqual(ctx.exception.code, 302)
        self.assertEqual(len(seen), 1)
        self.assertEqual(ctx.exception.url, request().full_url)

    def test_timeout_validation_precedes_upstream_and_counting(self):
        fake = Mock()
        bridge = deepseek_bridge.DeepSeekBridge(opener=fake)
        for value in (0, -1, float('nan'), float('inf'), -float('inf'), None, True, '1'):
            for path in ('/responses', '/responses/input_tokens'):
                for opener in (bridge, ai_transport.ModelOpener()):
                    with self.subTest(value=value, path=path, opener=type(opener)):
                        with self.assertRaises(ValueError):
                            opener.open(request(path), timeout=value)
        fake.assert_not_called()

    def test_small_and_large_timeouts_are_never_expanded(self):
        for timeout in (.01, 60, 180):
            fake = Mock(side_effect=lambda *a, **kw: io.BytesIO(json.dumps(chat()).encode()))
            bridge = deepseek_bridge.DeepSeekBridge(opener=fake)
            json.load(bridge.open(request(), timeout=timeout))
            passed = fake.call_args.kwargs['timeout']
            self.assertGreater(passed, 0)
            self.assertLessEqual(passed, timeout)

    def test_translation_time_is_charged_to_deadline(self):
        fake = Mock()
        bridge = deepseek_bridge.DeepSeekBridge(opener=fake)
        with patch.object(deepseek_bridge.time, 'monotonic', side_effect=[10, 11]):
            with self.assertRaises(TimeoutError):
                bridge.open(request(), timeout=.1)
        fake.assert_not_called()

    def test_late_response_is_not_returned_as_success(self):
        fake = Mock(return_value=io.BytesIO(json.dumps(chat()).encode()))
        bridge = deepseek_bridge.DeepSeekBridge(opener=fake)
        with patch.object(deepseek_bridge.time, 'monotonic', side_effect=[10, 10.01, 10.2]):
            with self.assertRaises(TimeoutError):
                bridge.open(request(), timeout=.1)
        self.assertAlmostEqual(fake.call_args.kwargs['timeout'], .09)

    def test_body_reads_reduce_socket_budget_and_stop_slow_trickle(self):
        from types import SimpleNamespace
        sock = Mock()
        response = Mock()
        response.fp = SimpleNamespace(raw=SimpleNamespace(_sock=sock))
        response.read1.side_effect = [b'a', b'b', b'c']
        with patch.object(deepseek_bridge.time, 'monotonic', side_effect=[10.01, 10.05, 10.11]):
            with self.assertRaises(TimeoutError):
                deepseek_bridge._read_before_deadline(response, 10.1)
        self.assertEqual(response.read1.call_count, 2)
        self.assertAlmostEqual(sock.settimeout.call_args_list[0].args[0], .09)
        self.assertAlmostEqual(sock.settimeout.call_args_list[1].args[0], .05)

    def test_missing_usage_and_model_remain_unknown_at_response_edge(self):
        for fields in ({'model': None}, {'model': '', 'usage': None}, {'model': 123, 'usage': {}}):
            result = deepseek_bridge.to_responses_result(chat(**fields), 'logical-role', 'deepseek-flash')
            self.assertEqual(result['model'], 'logical-role')
            self.assertEqual(result['provider_requested_model'], 'deepseek-flash')
            self.assertEqual(result['provider_backend'], 'deepseek')
            self.assertIsNone(result['provider_model_alias'])
            self.assertIsNone(result['provider_model_family'])
            self.assertEqual(result['usage'], {})

    def test_partial_usage_preserves_unknown_and_explicit_zero(self):
        for usage, expected in (
            ({'prompt_tokens': 5}, {'input_tokens': 5}),
            ({'completion_tokens': 0}, {'output_tokens': 0}),
            ({'prompt_tokens': 0, 'completion_tokens': 0},
             {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0}),
            ({'prompt_tokens': 5, 'completion_tokens': 3, 'prompt_cache_hit_tokens': 0,
              'prompt_tokens_details': {'cached_tokens': 4}},
             {'input_tokens': 5, 'output_tokens': 3, 'total_tokens': 8,
              'input_tokens_details': {'cached_tokens': 0}}),
        ):
            with self.subTest(usage=usage):
                self.assertEqual(deepseek_bridge.to_responses_result(chat(usage=usage),
                                 'logical-role', 'deepseek-flash')['usage'], expected)

    def test_reported_model_is_distinct_from_both_requested_names(self):
        result = deepseek_bridge.to_responses_result(chat(), 'logical-role', 'deepseek-flash')
        self.assertEqual(result['provider_backend'], 'deepseek/reported-model')
        self.assertEqual(result['provider_model_alias'], 'reported-model')
        self.assertIsNone(result['provider_model_family'])
        self.assertEqual(result['provider_requested_model'], 'deepseek-flash')

    def test_malformed_usage_is_not_coerced_to_measurements(self):
        for value in (-1, True, 1.5, '5', float('inf')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                deepseek_bridge.to_responses_result(chat(usage={'prompt_tokens': value}), 'logical', 'alias')

    def test_core_receipt_preserves_unknown_counts_cost_and_response_model(self):
        from assisthub_core.usage import deepseek_adapter
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript((HERE.parent / 'core/assisthub_core/schema_v1.sql').read_text())
        for model in (None, 'reported-model'):
            fake = lambda *a, **kw: io.BytesIO(json.dumps(chat(model=model)).encode())
            bridge = deepseek_bridge.DeepSeekBridge(opener=fake)
            response = deepseek_adapter.wrap(bridge, subsystem='fixture', sink=db)(request())
            self.assertEqual(json.load(response)['usage'], {})
            row = db.execute('SELECT requested_model, response_model, input_tokens, output_tokens, '
                             'cached_input_tokens, cost_usd, cost_status FROM usage_ledger').fetchone()
            self.assertEqual(row, ('logical-role', model, None, None, None, None, 'unknown'))
            db.execute('DELETE FROM usage_ledger')


@unittest.skipUnless(os.environ.get('RELEASE_DIR'), 'RELEASE_DIR needed for saved caller sources')
class IndependentCallers(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            'ASSISTHUB_AI_BACKEND': 'deepseek', 'DEEPSEEK_API_KEY': 'fixture',
            'OPENAI_BASE_URL': 'https://api.openai.com',
            'ASSISTHUB_AI_PROXY_REQUIRED': 'false', 'ASSISTHUB_AI_PROXY_URL': '',
        })
        env.start()
        self.addCleanup(env.stop)
        network = patch('socket.socket.connect', side_effect=AssertionError('network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        sys.path.insert(1, os.environ['RELEASE_DIR'])
        self.addCleanup(sys.path.remove, os.environ['RELEASE_DIR'])

    def use_response(self, payload):
        self.calls = []
        def fake(req, timeout):
            self.calls.append((json.loads(req.data), timeout))
            return io.BytesIO(json.dumps(payload).encode())
        factory = patch.object(deepseek_bridge, 'bridge_from_env',
                               lambda opener=None: deepseek_bridge.DeepSeekBridge(key='fixture', opener=fake))
        factory.start()
        self.addCleanup(factory.stop)

    def test_responses_transport_accepts_logical_role_and_preserves_partial_usage(self):
        import budget_gateway
        from response_transport import ResponsesTransport, safe_opener
        body = budget_gateway.build_request(next(iter(budget_gateway.ROLES)),
                                            {'text': 'fixture'}, 'Fixture', {'type': 'object'})
        for usage in (None, {}, {'prompt_tokens': 5}, {'completion_tokens': 0}):
            with self.subTest(usage=usage):
                self.use_response(chat(usage=usage))
                output, meta = ResponsesTransport(safe_opener(), 'https://api.openai.com', 'fixture').generate(body)
                self.assertEqual(output, {})
                self.assertEqual(meta['provider_model'], body['model'])  # legacy logical identity
                self.assertNotIn('total_tokens', meta['usage'])
                self.assertEqual(meta['usage'], deepseek_bridge._responses_usage(usage))
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(self.calls[0][0]['model'], 'deepseek-flash')
                self.assertLessEqual(self.calls[0][1], 120)

    def test_provider_screen_retains_schema_validation_and_its_small_timeout(self):
        import provider
        content = {'needs_formal_extraction': True, 'complexity': 'low', 'reason': 'fixture'}
        self.use_response(chat(usage=None, choices=[{'finish_reason': 'stop',
                                                   'message': {'content': json.dumps(content)}}]))
        caller = provider.Provider(base_url='https://api.openai.com', key='fixture', timeout=.01)
        output, meta = caller.shadow_screen({'text': 'fixture'})
        self.assertEqual(output, content)
        self.assertEqual(meta['usage'], {})
        self.assertEqual(meta['provider_model'], meta['model'])
        self.assertGreater(self.calls[0][1], 0)
        self.assertLessEqual(self.calls[0][1], .01)

    def test_provider_still_rejects_invalid_structured_output(self):
        import provider
        self.use_response(chat())  # {} violates the screening schema
        with self.assertRaises(provider.ProviderFailure) as ctx:
            provider.Provider(base_url='https://api.openai.com', key='fixture').shadow_screen({})
        self.assertEqual(str(ctx.exception), 'invalid_structured_output')

    def test_budget_counter_remains_local_upper_bound(self):
        import budget_gateway
        self.use_response(chat())
        body = budget_gateway.build_request(next(iter(budget_gateway.ROLES)),
                                            {'text': 'fixture'}, 'Fixture', {'type': 'object'})
        count = budget_gateway.count_request(body, ai_transport.ModelOpener().open,
                                            'https://api.openai.com', 'fixture')
        self.assertGreater(count, 0)
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
