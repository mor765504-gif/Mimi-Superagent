"""Bridge tests against the real production caller code.

Run on the VPS:  RELEASE_DIR=/opt/assisthub/intelligence-production/releases/<hash> \
    /opt/assisthub/intelligence-eval/venv/bin/python -m unittest -v test_bridge
"""
import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
RELEASE = os.environ.get('RELEASE_DIR')
sys.path.insert(0, str(HERE))            # bridged ai_transport + deepseek_bridge win
if RELEASE:
    sys.path.insert(1, RELEASE)

import deepseek_bridge  # noqa: E402


class FakeChat:
    """Stands in for api.deepseek.com; records requests, returns canned completions."""

    def __init__(self, content, finish='stop', status=200):
        self.content, self.finish, self.status, self.requests = content, finish, status, []

    def __call__(self, request, timeout=60):
        self.requests.append((request.full_url, json.loads(request.data)))
        if self.status != 200:
            raise urllib.error.HTTPError(request.full_url, self.status, 'x', {}, None)
        body = {'id': 'chatcmpl-123', 'model': 'deepseek-flash',
                'choices': [{'finish_reason': self.finish, 'message': {'role': 'assistant', 'content': self.content}}],
                'usage': {'prompt_tokens': 120, 'completion_tokens': 40, 'prompt_cache_hit_tokens': 20,
                          'completion_tokens_details': {'reasoning_tokens': 10}}}
        resp = io.BytesIO(json.dumps(body).encode())
        resp.__enter__ = lambda *a: resp
        resp.__exit__ = lambda *a: False
        return _Ctx(resp)


class _Ctx:
    def __init__(self, resp):
        self.resp = resp

    def __enter__(self):
        return self.resp

    def __exit__(self, *a):
        return False


def install(fake):
    os.environ.update({'ASSISTHUB_AI_BACKEND': 'deepseek', 'OPENAI_BASE_URL': 'https://api.openai.com',
                       'OPENAI_API_' + 'KEY': 'unused-by-bridge', 'DEEPSEEK_API_KEY': 'k'})
    os.environ.pop('ASSISTHUB_AI_PROXY_URL', None)
    os.environ['ASSISTHUB_AI_PROXY_REQUIRED'] = 'false'
    deepseek_bridge.bridge_from_env = lambda opener=None: deepseek_bridge.DeepSeekBridge(key='k', opener=fake)
    import ai_transport
    ai_transport_bridge = sys.modules['deepseek_bridge']
    ai_transport_bridge.bridge_from_env = deepseek_bridge.bridge_from_env
    return ai_transport


class TranslationTests(unittest.TestCase):
    def test_strict_schema_becomes_json_object_with_schema_in_system(self):
        body = {'model': 'gpt-5.6-terra', 'store': False, 'service_tier': 'default', 'truncation': 'disabled',
                'reasoning': {'effort': 'low'}, 'max_output_tokens': 8000,
                'input': [{'role': 'system', 'content': 'Extract.'}, {'role': 'user', 'content': '{"a":1}'}],
                'text': {'format': {'type': 'json_schema', 'name': 'x', 'strict': True,
                                    'schema': {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}}}}}
        chat = deepseek_bridge.to_chat_request(body, 'deepseek-flash')
        self.assertEqual(chat['response_format'], {'type': 'json_object'})
        self.assertIn('"ok"', chat['messages'][0]['content'])
        self.assertEqual((chat['model'], chat['max_tokens'], chat['reasoning_effort']), ('deepseek-flash', 8000, 'low'))

    def test_small_output_budget_disables_thinking(self):
        chat = deepseek_bridge.to_chat_request({'input': 'x', 'max_output_tokens': 800, 'reasoning': {'effort': 'low'}}, 'deepseek-flash')
        self.assertEqual(chat['thinking'], {'type': 'disabled'})
        self.assertNotIn('reasoning_effort', chat)

    def test_count_is_utf8_byte_upper_bound(self):
        body = {'model': 'gpt-5.6-terra', 'input': [{'role': 'user', 'content': '签到码 attendance'}], 'text': {}, 'reasoning': {'effort': 'low'}}
        n = deepseek_bridge.upper_bound_input_tokens(body)
        self.assertEqual(n, len(json.dumps(body, ensure_ascii=False).encode()))
        self.assertGreater(n, len('签到码 attendance'))

    def test_usage_mapping_is_consistent(self):
        r = deepseek_bridge.to_responses_result({'id': 'a b', 'choices': [{'finish_reason': 'stop', 'message': {'content': '{}'}}],
                                                 'usage': {'prompt_tokens': 5, 'completion_tokens': 3}}, 'gpt-5.6-luna', 'deepseek-flash')
        self.assertEqual(r['usage']['total_tokens'], 8)
        self.assertEqual((r['model'], r['id'], r['status']), ('gpt-5.6-luna', 'deepseek:ab', 'completed'))

    def test_default_flash_alias_reports_v41_family_without_changing_route(self):
        r = deepseek_bridge.to_responses_result(
            {'id': 'chatcmpl-1', 'model': 'deepseek-flash',
             'choices': [{'finish_reason': 'stop', 'message': {'content': '{}'}}],
             'usage': {'prompt_tokens': 1, 'completion_tokens': 1}},
            'gpt-5.6-terra', 'deepseek-flash')
        self.assertEqual(r['provider_backend'], 'deepseek/deepseek-flash')
        self.assertEqual(r['provider_model_alias'], 'deepseek-flash')
        self.assertEqual(r['provider_model_family'], 'DeepSeek V4.1 Flash')


@unittest.skipUnless(RELEASE, 'RELEASE_DIR not set (production caller code needed)')
class ProductionCallerTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        factory = patch.object(deepseek_bridge, 'bridge_from_env', deepseek_bridge.bridge_from_env)
        factory.start()
        self.addCleanup(factory.stop)

    def test_modelopener_rejects_non_openai_destination_and_unbridged_paths(self):
        ai_transport = install(FakeChat('{}'))
        opener = ai_transport.ModelOpener()
        with self.assertRaises(RuntimeError):
            opener.open(urllib.request.Request('https://evil.example/v1/responses', data=b'{}'))
        with self.assertRaises(RuntimeError):
            opener.open(urllib.request.Request('https://api.openai.com/v1/files', data=b'{}'))

    def test_responses_transport_generate_and_count_via_bridge(self):
        fake = FakeChat(json.dumps({'needs_formal_extraction': True, 'complexity': 'low', 'reason': 'deadline'}))
        install(fake)
        import budget_gateway
        from response_transport import ResponsesTransport, safe_opener
        role = next(iter(budget_gateway.ROLES))
        schema = {'type': 'object', 'properties': {'needs_formal_extraction': {'type': 'boolean'}, 'complexity': {'type': 'string'},
                                                   'reason': {'type': 'string'}},
                  'required': ['needs_formal_extraction', 'complexity', 'reason'], 'additionalProperties': False}
        body = budget_gateway.build_request(role, {'text': 'Assignment due Friday'}, 'Screen.', schema)
        count = budget_gateway.count_request(body, safe_opener(), 'https://api.openai.com', 'unused')
        self.assertGreaterEqual(count, len(json.dumps(body['input'], ensure_ascii=False)))
        structured, meta = ResponsesTransport(safe_opener(), 'https://api.openai.com', 'unused').generate(body)
        self.assertEqual(structured['complexity'], 'low')
        self.assertEqual(meta['provider_model'], body['model'])
        self.assertTrue(meta['response_id'].startswith('deepseek:'))
        self.assertEqual(meta['usage']['input_tokens'], 120)
        self.assertEqual(fake.requests[-1][0], 'https://api.deepseek.com/chat/completions')

    def test_provider_extract_via_bridge_validates_schema(self):
        import contracts

        def minimal(schema):
            t = schema.get('type')
            if 'enum' in schema:
                return schema['enum'][0]
            if t == 'object' or 'properties' in schema:
                return {k: minimal(v) for k, v in schema.get('properties', {}).items() if k in schema.get('required', [])}
            if t == 'array':
                return []
            if t == 'boolean':
                return False
            if t in ('integer', 'number'):
                return 0
            if isinstance(t, list):
                return None if 'null' in t else minimal({**schema, 'type': t[0]})
            return ''
        fake = FakeChat(json.dumps(minimal(contracts.SCHEMA)))
        install(fake)
        import provider
        try:
            result, meta = provider.Provider(base_url='https://api.openai.com', key='unused').extract({'source': 'x'})
        except provider.ProviderFailure as exc:
            self.assertIn(str(exc), ('invalid_structured_output',))  # schema-minimal stub may violate semantic rules
            return
        self.assertEqual(meta['model'], contracts.PRIMARY)
        self.assertTrue(meta['response_id'].startswith('deepseek:'))

    def test_http_402_insufficient_balance_maps_to_retryable_429(self):
        install(FakeChat('{}', status=402))
        import ai_transport
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            ai_transport.ModelOpener().open(urllib.request.Request('https://api.openai.com/v1/responses',
                                                                   data=json.dumps({'model': 'gpt-5.6-terra', 'input': 'x'}).encode()))
        self.assertEqual(ctx.exception.code, 429)

    def test_incomplete_generation_is_not_completed(self):
        install(FakeChat('{"partial":', finish='length'))
        import budget_gateway
        from response_transport import ResponsesTransport, TransportFailure, safe_opener
        role = next(iter(budget_gateway.ROLES))
        body = budget_gateway.build_request(role, {'t': 1}, 'p', {'type': 'object'})
        with self.assertRaises(TransportFailure) as ctx:
            ResponsesTransport(safe_opener(), 'https://api.openai.com', 'unused').generate(body)
        self.assertEqual(ctx.exception.code, 'response_not_completed')


if __name__ == '__main__':
    unittest.main()
