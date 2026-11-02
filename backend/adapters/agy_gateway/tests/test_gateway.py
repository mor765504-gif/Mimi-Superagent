import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from adapters.agy_gateway import protocol
from adapters.agy_gateway.server import Config, ConfigError, check_version
from adapters.agy_gateway.tests.support import SCHEMA, GatewayFixture, make_config

MEDIUM = 'gemini-3.8-flash-medium'


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_rejects_unsafe_or_unpinned_configuration(self):
        base = make_config(self.tmp.name)
        cases = [{'expected_version': ''},
                 {'argv': base.argv + ['--dangerously-skip-permissions']},
                 {'argv': base.argv + ['--yolo=true']},
                 {'argv': base.argv + ['{prompt}']},
                 {'argv': ['--model', '{model}']},
                 {'input_line': {'type': 'user'}},
                 {'pass_env': ['HOME', 'OPENROUTER_API_KEY']},
                 {'models': []},
                 {'binary': 'agy'},
                 {'region_proxy': 'http://user:pw@127.0.0.1:18082'},
                 {'region_proxy': 'http://203.0.113.5:18081'},
                 {'region_proxy': 'http://127.0.0.1'}]
        for change in cases:
            with self.subTest(change=change), self.assertRaises(ConfigError):
                make_config(self.tmp.name, **change)

    def test_version_is_pinned(self):
        config = make_config(self.tmp.name)
        check_version(config)
        with patch.dict(os.environ, {}, clear=False):
            bad = make_config(self.tmp.name, expected_version='1.2.16')
            with self.assertRaises(ConfigError):
                check_version(bad)

    def test_config_file_must_not_be_writable_by_others(self):
        path = os.path.join(self.tmp.name, 'gateway.json')
        with open(path, 'w') as out:
            json.dump({}, out)
        os.chmod(path, 0o666)
        with self.assertRaises(ConfigError):
            Config.load(path)

    def test_error_text_maps_to_fixed_reasons(self):
        self.assertEqual(protocol.classify('RESOURCE_EXHAUSTED: Quota exceeded'), 'quota')
        self.assertEqual(protocol.classify('AGY_ERROR: not signed in'), 'auth')
        self.assertEqual(protocol.classify('something odd'), 'agent_error')
        self.assertEqual(protocol.classify('FAILED_PRECONDITION: User location is not supported for the API use.'),
                         'region')
        self.assertEqual(protocol.classify('Your current account is not eligible for Gemini Code Assist for '
                                           'individuals because it is not currently available in your location.'),
                         'region')
        reply = protocol.result_reply({'event': 'result', 'result': {'status': 'ERROR',
                                                                     'error': 'secret prompt text'}}, 'm')
        self.assertEqual(reply, {'ok': False, 'error': 'agent_error'})
        reply = protocol.result_reply({'event': 'result', 'result': {
            'status': 'SUCCESS', 'response': 'ok\n', 'error': '',
            'usage': {'input_tokens': 11739, 'output_tokens': 11, 'cache_read_tokens': 0}}}, 'm')
        self.assertEqual((reply['ok'], reply['text'], reply['usage']['input_tokens']), (True, 'ok\n', 11739))
        self.assertFalse(protocol.is_result({'type': 'result'}))


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fx = await GatewayFixture().start()

    async def asyncTearDown(self):
        await self.fx.stop()

    async def test_session_reuses_one_process_and_cleans_up(self):
        ask, writer = await self.fx.connect()
        self.assertEqual(await ask({'op': 'session_start', 'model': MEDIUM, 'schema': SCHEMA}), {'ok': True})
        first = await ask({'op': 'session_turn', 'prompt': 'one', 'timeout': 10})
        second = await ask({'op': 'session_turn', 'prompt': 'two', 'timeout': 10})
        a, b = json.loads(first['text']), json.loads(second['text'])
        self.assertEqual((a['turn'], b['turn']), (1, 2))
        self.assertEqual(a['pid'], b['pid'])
        self.assertEqual(a['schema'], SCHEMA)
        self.assertEqual(first['usage'], {'input_tokens': 10, 'output_tokens': 5, 'cache_read_tokens': 3})
        self.assertEqual(os.listdir(self.fx.config.schema_dir), [os.path.basename(a['argv'][-1])])
        writer.write(b'{"op":"session_close"}\n')
        await writer.drain()
        for _ in range(50):
            if not alive(a['pid']) and not os.listdir(self.fx.config.schema_dir):
                break
            await asyncio.sleep(0.1)
        self.assertFalse(alive(a['pid']))
        self.assertEqual(os.listdir(self.fx.config.schema_dir), [])
        self.assertEqual(self.fx.gateway.active, 0)

    async def test_agy_gets_fixed_argv_empty_cwd_and_scrubbed_env(self):
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'leak', 'HOME': '/home/agy'}):
            ask, _ = await self.fx.connect()
            reply = await ask({'op': 'infer_once', 'model': MEDIUM, 'schema': SCHEMA, 'prompt': 'private words'})
        seen = json.loads(reply['text'])
        self.assertNotIn('OPENROUTER_API_KEY', seen['env'])
        self.assertIn('HOME', seen['env'])
        self.assertEqual(seen['auto_update'], 'true')
        self.assertEqual(seen['cwd'], os.path.realpath(self.fx.config.workdir))
        self.assertEqual(seen['argv'][:4], ['--agent', 'assisthub-inference', '--model', MEDIUM])
        self.assertNotIn('private words', ' '.join(seen['argv']))
        self.assertEqual(seen['prompt'], 'private words')

    async def test_client_cannot_choose_model_or_skip_session(self):
        ask, _ = await self.fx.connect()
        self.assertEqual(await ask({'op': 'session_start', 'model': 'gemini-9-ultra', 'schema': SCHEMA}),
                         {'ok': False, 'error': 'model_not_allowed'})
        self.assertEqual(await ask({'op': 'session_start', 'model': MEDIUM, 'schema': {'type': 'string'}}),
                         {'ok': False, 'error': 'invalid_request'})
        self.assertEqual(await ask({'op': 'session_turn', 'prompt': 'x'}), {'ok': False, 'error': 'no_session'})
        self.assertEqual(await ask({'op': 'shell', 'cmd': 'id'}), {'ok': False, 'error': 'invalid_request'})

    async def test_quota_auth_and_timeout_are_reported_without_text(self):
        ask, _ = await self.fx.connect()
        self.assertEqual(await ask({'op': 'infer_once', 'model': MEDIUM, 'schema': SCHEMA, 'prompt': 'QUOTA'}),
                         {'ok': False, 'error': 'quota'})
        ask, _ = await self.fx.connect()
        self.assertEqual(await ask({'op': 'infer_once', 'model': MEDIUM, 'schema': SCHEMA, 'prompt': 'AUTHFAIL'}),
                         {'ok': False, 'error': 'auth'})
        ask, _ = await self.fx.connect()
        self.assertEqual(await ask({'op': 'infer_once', 'model': MEDIUM, 'schema': SCHEMA, 'prompt': 'HANG',
                                    'timeout': 0.5}), {'ok': False, 'error': 'timeout'})
        for _ in range(50):
            if self.fx.gateway.active == 0:
                break
            await asyncio.sleep(0.1)
        self.assertEqual(self.fx.gateway.active, 0)

    async def test_concurrent_sessions_are_capped_and_disconnect_kills_process(self):
        holders = []
        for _ in range(2):
            ask, writer = await self.fx.connect()
            await ask({'op': 'session_start', 'model': MEDIUM, 'schema': SCHEMA})
            holders.append((ask, writer))
        ask, _ = await self.fx.connect()
        self.assertEqual(await ask({'op': 'session_start', 'model': MEDIUM, 'schema': SCHEMA}),
                         {'ok': False, 'error': 'busy'})
        pid = json.loads((await holders[0][0]({'op': 'session_turn', 'prompt': 'x'}))['text'])['pid']
        holders[0][1].close()
        for _ in range(50):
            # Child exit precedes pipe cleanup and release of the session slot.
            if not alive(pid) and self.fx.gateway.active == 1:
                break
            await asyncio.sleep(0.1)
        self.assertFalse(alive(pid))
        self.assertEqual(self.fx.gateway.active, 1)
        self.assertEqual(await ask({'op': 'session_start', 'model': MEDIUM, 'schema': SCHEMA}), {'ok': True})

    async def test_socket_is_not_world_accessible(self):
        self.assertEqual(os.stat(self.fx.socket).st_mode & 0o777, 0o660)


class RegionProxyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await self.fx.stop()

    async def test_region_proxy_is_used_from_the_first_request(self):
        self.fx = await GatewayFixture().start(region_proxy='http://127.0.0.1:18082')
        ask, held = await self.fx.connect()
        self.assertEqual(await ask({'op': 'session_start', 'model': MEDIUM, 'schema': SCHEMA}), {'ok': True})
        first = await ask({'op': 'session_turn', 'prompt': 'REGION one'})
        self.assertTrue(first['ok'], first)
        first = json.loads(first['text'])
        self.assertEqual((first['proxy'], first['turn']), ('http://127.0.0.1:18082', 1))  # no direct attempt
        second = json.loads((await ask({'op': 'session_turn', 'prompt': 'REGION two'}))['text'])
        self.assertEqual(second['turn'], 2)  # same proxied process kept the conversation
        ask, _ = await self.fx.connect()
        fresh = await ask({'op': 'infer_once', 'model': MEDIUM, 'schema': SCHEMA, 'prompt': 'plain'})
        self.assertEqual(json.loads(fresh['text'])['proxy'], 'http://127.0.0.1:18082')
        held.close()

    async def test_without_proxy_region_refusal_is_reported(self):
        self.fx = await GatewayFixture().start()
        ask, _ = await self.fx.connect()
        self.assertEqual(await ask({'op': 'infer_once', 'model': MEDIUM, 'schema': SCHEMA, 'prompt': 'REGION'}),
                         {'ok': False, 'error': 'region'})
        ask, _ = await self.fx.connect()
        plain = await ask({'op': 'infer_once', 'model': MEDIUM, 'schema': SCHEMA, 'prompt': 'plain'})
        self.assertIsNone(json.loads(plain['text'])['proxy'])
