"""Focused product IPC closure checks; local kernel peers, fixture effect counts.

macOS results are not Linux cross-UID evidence. The delayed request regression
forces the early-close ordering without depending on an OS-specific reset race.
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location('peer_error_bridge', ROOT / '.local/backend/deploy/hermes/ui26_connections_bridge.py')
bridge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bridge)
BINDINGS = {'isolated': dict(profile='isolated', bot_id='isolated-bot')}
DENIED = {'error': {'code': 'wecom_bridge_peer_denied', 'status': 403}}


class Adapter:
    _bot_id = 'isolated-bot'
    is_connected = False
    _ws = _listen_task = None

    def __init__(self):
        self.calls = []

    async def connect(self):
        self.calls.append('connect')
        self.is_connected = True
        self._ws = SimpleNamespace(closed=False)
        self._listen_task = SimpleNamespace(done=lambda: False)
        return True

    async def disconnect(self):
        self.calls.append('disconnect')
        self.is_connected = False
        self._ws = self._listen_task = None


def runner(adapter):
    return SimpleNamespace(_primary_profile_name='isolated', adapters={'wecom': adapter},
                           _authorization_adapter=lambda *unused: adapter)


class PeerErrorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='u07-a6-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.root.chmod(0o700)
        self.adapter = Adapter()
        self.server = await bridge.NativeBridge(runner(self.adapter), self.root / 'bridge.sock',
                                               BINDINGS, 'wecom').start()
        self.addAsyncCleanup(self.server.close)

    def client(self):
        return bridge.BridgeClient(self.server.path, 'isolated', 'isolated', 'isolated-bot')

    def deny_current_peer(self):
        # Real kernel identity remains unchanged; only the trusted host allowlist
        # excludes it. No mock peer identity and no account/group mutations.
        self.server.allowed_peer_uids = frozenset({os.getuid() + 1})

    async def test_denial_waits_for_one_bounded_request_before_close(self):
        self.deny_current_peer()
        reader, writer = await asyncio.open_unix_connection(str(self.server.path))
        try:
            # Old server sends denial and closes before this delayed client can
            # send. On Linux that races sendall/unread-data reset in BridgeClient.
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(reader.readline(), 0.05)
            writer.write(b'{"operation":"connect","uid":1}\n')
            await writer.drain()
            self.assertEqual(json.loads(await asyncio.wait_for(reader.readline(), 1)), DENIED)
            self.assertEqual(await asyncio.wait_for(reader.read(), 1), b'')
            self.assertEqual(self.adapter.calls, [])
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_real_client_and_forged_frames_never_call_adapter(self):
        self.deny_current_peer()
        for _ in range(16):
            with self.assertRaises(bridge.BridgeError) as caught:
                await asyncio.to_thread(self.client().call, 'connect')
            self.assertEqual((caught.exception.code, caught.exception.status),
                             ('wecom_bridge_peer_denied', 403))
        for raw in (b'not-json\n', b'\xff\n', b'{"uid":1,"operation":"disconnect"}\n',
                    b'x' * (bridge.LIMIT - 1) + b'\n'):
            reader, writer = await asyncio.open_unix_connection(str(self.server.path))
            try:
                writer.write(raw)
                await writer.drain()
                self.assertEqual(json.loads(await asyncio.wait_for(reader.readline(), 1)), DENIED)
            finally:
                writer.close()
                await writer.wait_closed()
        self.assertEqual(self.adapter.calls, [])
        self.server.allowed_peer_uids = frozenset({os.getuid()})
        self.assertTrue((await asyncio.to_thread(self.client().call, 'connect'))['healthy'])
        self.assertFalse((await asyncio.to_thread(self.client().call, 'disconnect'))['healthy'])
        self.assertEqual(self.adapter.calls, ['connect', 'disconnect'])

    async def test_authentication_precedes_opaque_receive_and_no_json_dispatch(self):
        events = []
        class Reader:
            async def readline(self):
                events.append('receive')
                return b'{"operation":"connect"}\n'
        class Writer:
            def get_extra_info(self, key): return object()
            def write(self, raw):
                events.append('response')
                self.response = raw
            async def drain(self): pass
            def close(self): events.append('close')
            async def wait_closed(self): pass
        def peer(sock):
            events.append('authenticate')
            return os.getuid() + 1
        writer = Writer()
        with patch.object(bridge, 'peer_uid', side_effect=peer), \
             patch.object(bridge.json, 'loads', side_effect=AssertionError('denied JSON parsed')), \
             patch.object(self.server, 'dispatch', side_effect=AssertionError('denied dispatch')):
            await self.server.handle(Reader(), writer)
        self.assertEqual(events, ['authenticate', 'receive', 'response', 'close'])
        self.assertEqual(json.loads(writer.response), DENIED)
        self.assertEqual(self.adapter.calls, [])

    async def test_denied_timeout_or_frame_overflow_keeps_auth_error_and_bounds(self):
        for error in (asyncio.TimeoutError(), ValueError('over limit')):
            with self.subTest(error=type(error).__name__):
                reader = SimpleNamespace(readline=AsyncMock(return_value=b''))
                writer = SimpleNamespace(get_extra_info=lambda key: object(), write=lambda raw: None,
                    drain=AsyncMock(), close=lambda: None, wait_closed=AsyncMock())
                responses = []
                writer.write = responses.append
                async def limited(coro, timeout):
                    self.assertEqual(timeout, 5)
                    coro.close()
                    raise error
                with patch.object(bridge, 'peer_uid', return_value=os.getuid()+1), \
                     patch.object(bridge.asyncio, 'wait_for', side_effect=limited):
                    await self.server.handle(reader, writer)
                self.assertEqual(reader.readline.call_count, 1)
                self.assertEqual(json.loads(responses[0]), DENIED)
                self.assertEqual(self.adapter.calls, [])

    async def test_authorized_invalid_frames_remain_errors_without_effects(self):
        for raw in (b'not-json\n', b'\xff\n', b'[]\n', b'x' * bridge.LIMIT + b'\n'):
            reader, writer = await asyncio.open_unix_connection(str(self.server.path))
            try:
                writer.write(raw)
                await writer.drain()
                reply = json.loads(await asyncio.wait_for(reader.readline(), 1))
                self.assertEqual(reply, {'error': {'code':'wecom_bridge_request_invalid', 'status':400}})
            finally:
                writer.close()
                await writer.wait_closed()
        self.assertEqual(self.adapter.calls, [])

    async def test_eof_partial_frame_is_denied_or_invalid_without_effects(self):
        for allowed in (True, False):
            self.server.allowed_peer_uids = {os.getuid() if allowed else os.getuid()+1}
            reader, writer = await asyncio.open_unix_connection(str(self.server.path))
            try:
                writer.write(b'{"operation":"connect"}')
                await writer.drain()
                writer.write_eof()
                expected = {'error': {'code': 'wecom_bridge_request_invalid', 'status': 400}} if allowed else DENIED
                self.assertEqual(json.loads(await asyncio.wait_for(reader.readline(), 1)), expected)
            finally:
                writer.close()
                await writer.wait_closed()
        self.assertEqual(self.adapter.calls, [])


if __name__ == '__main__':
    unittest.main()
