"""Offline fixture only: actual I0 Core/U07/consumer/projector; fake platform ACK."""
import asyncio
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ack_entry import Authorization, HostPorts, TEXT, KEY, inspect, main, run_once
from assisthub_core.store import Store
from adapters.ui26_connections import ConnectionService
from adapters.notify.ui26_notifications import (
    NotificationSources, NotificationService, ReservedOutbox, TrustedChannels)
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer


class FakePlatformAdapter:
    is_connected = True
    _ws = SimpleNamespace(closed=False)
    _bot_id = 'fixture-bot'

    def __init__(self, uncertain=False):
        self.calls = []
        self.uncertain = uncertain

    async def _send_proactive_markdown(self, chat, content):
        self.calls.append((chat, content))
        if self.uncertain:
            raise TimeoutError('synthetic lost ACK after possible external effect')
        return {'errcode': 0, 'headers': {'req_id': 'FIXTURE-ONLY-ACK'}}


class SyntheticU07Runtime:
    def observe(self):
        return dict(configured=True, authorized=True, healthy=True,
            target='fixture-profile/fixture-bot', permissions=['receive'],
            lifecycle_enabled=True, consumer_ready=True)


class AcceptanceEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Retained, including UNKNOWN journals; never remove spools/receipts.
        cls.root = Path(tempfile.mkdtemp(prefix='u12-a4-fixtures-', dir='/private/tmp'))
        print('SYNTHETIC_STATE_RETAINED=' + str(cls.root), flush=True)
        cls.loop = asyncio.new_event_loop()
        ready = threading.Event()
        def serve():
            asyncio.set_event_loop(cls.loop)
            cls.loop.call_soon(ready.set)
            cls.loop.run_forever()
        cls.thread = threading.Thread(target=serve, daemon=True)
        cls.thread.start()
        if not ready.wait(5):
            raise RuntimeError('fixture loop did not start')

    @classmethod
    def tearDownClass(cls):
        async def finish():
            await cls.loop.shutdown_default_executor()
        asyncio.run_coroutine_threadsafe(finish(), cls.loop).result(5)
        cls.loop.call_soon_threadsafe(cls.loop.stop)
        cls.thread.join(5)
        cls.loop.close()

    def setUp(self):
        self.case = self.root / self._testMethodName
        self.case.mkdir()
        self.store = Store(self.case / 'synthetic-u07.sqlite3', self.case / 'blobs')
        self.addCleanup(self.store.close)
        self.identity = dict(authenticated=True, principal='fixture-principal',
            profile='fixture-profile', allowed_sessions=['isolated-synthetic-session'])
        scope = ('fixture-principal', 'fixture-profile')
        # Fixture setup ONLY: real U07 tables in synthetic Core, no action/connect.
        self.store.conn.execute('INSERT INTO ui26_source_bindings VALUES (?,?,?,?,?,?)',
            (*scope, 'wecom', 'fixture-profile/fixture-bot', 1, 1))
        self.store.conn.commit()
        self.connections = ConnectionService(self.store,
            {scope: {'wecom': SyntheticU07Runtime()}}, {scope: {'wecom': ['receive']}})
        feed_id = 'feed:ai_daily:u12-a4-fixture-owned'
        feed = self.case / 'fixture-owned-feedstore.json'
        # This test-owned authoritative source contains ONLY the authorized text.
        # No arbitrary body is passed to submit or a browser endpoint.
        feed.write_text(json.dumps(dict(content_id=feed_id, title=TEXT), ensure_ascii=False))
        case = self
        class FixtureOwnedFeedStore:
            def detail(self, identity, content_id):
                case.assertEqual(identity, case.identity)
                case.assertEqual(content_id, feed_id)
                return json.loads(feed.read_text())
        self.adapter = FakePlatformAdapter()
        self.auth = Authorization('wecom', 'fixture-profile', 'fixture-recipient')
        self.ports = HostPorts(lambda selector: dict(self.identity), 'fixture-selector',
            NotificationSources(None, FixtureOwnedFeedStore()), dict(content_id=feed_id),
            self.connections, dict(label='explicit fixture send grant',
                to='chat:fixture-recipient', binding_target='fixture-profile/fixture-bot'),
            lambda: self.adapter, self.loop)

    def execute(self):
        # Any accidental network use in this local verification fails immediately.
        with patch('socket.socket.connect', side_effect=AssertionError('fixture forbids network')):
            return run_once(self.case / 'attempt', self.auth, self.ports, fixture=True)

    def test_actual_chain_ack_replay_and_read_reopen(self):
        result = self.execute()
        self.assertEqual(result['status'], 'PASS', result)
        self.assertTrue(all(result['checks'].values()))
        self.assertEqual(self.adapter.calls, [('fixture-recipient', TEXT)])
        self.assertEqual(result['reopened']['remote_receipt_id'], 'FIXTURE-ONLY-ACK')
        root = self.case / 'attempt'
        before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
        observed = inspect(root)
        after = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
        self.assertEqual(before, after, 'inspect must not mutate attempt/spool/database')
        self.assertEqual(observed['receipts'][0]['attempts'], 1)
        self.assertEqual(observed['items'][0]['read_at'], result['reopened']['read_at'])
        with self.assertRaises(FileExistsError):
            self.execute()
        self.assertEqual(len(self.adapter.calls), 1)

    def test_unknown_retains_original_and_never_retries(self):
        self.adapter.uncertain = True
        result = self.execute()
        self.assertEqual(result['status'], 'FAIL')
        self.assertEqual(result['receipt_projection']['status'], 'delivery_unknown')
        self.assertFalse(result['receipt_projection']['delivered'])
        self.assertFalse(result['retry_permitted'])
        root = self.case / 'attempt'
        reopened = Store(root / 'core.sqlite3', root / 'blobs')
        try:
            service = NotificationService(reopened, ReservedOutbox(root / 'spool', source='ui26'),
                self.ports.sources, TrustedChannels(self.connections,
                    {('fixture-principal', 'fixture-profile'): {'acceptance': self.ports.send_grant}}))
            replay = service.submit(self.identity, dict(reference=self.ports.reference,
                channel_id='acceptance', dedupe_key=KEY, action='notify'))
            self.assertTrue(replay['replayed'])
            self.assertEqual(replay['item']['outbox_id'], result['initial']['outbox_id'])
            self.assertEqual(replay['item']['status'], 'delivery_unknown')
            self.assertEqual(list((root / 'spool' / 'new').iterdir()), [])
        finally:
            reopened.close()
        # Actual restarted consumer over same journal cannot resend UNKNOWN.
        future = asyncio.run_coroutine_threadsafe(
            OutboxConsumer(root / 'spool', lambda: self.adapter).process_once(), self.loop)
        future.result(5)
        with self.assertRaises(FileExistsError):
            self.execute()
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertEqual(inspect(root)['receipts'][0]['status'], 'delivery_unknown')

    def test_no_send_grant_or_current_permission_creates_no_attempt(self):
        self.ports = replace(self.ports, send_grant={})
        with self.assertRaises(ValueError):
            self.execute()
        self.ports = replace(self.ports, send_grant=dict(label='explicit',
            to='chat:fixture-recipient', binding_target='fixture-profile/fixture-bot'))
        self.adapter._bot_id = 'wrong-fixture-bot'
        with self.assertRaises(ValueError):
            self.execute()
        self.adapter._bot_id = 'fixture-bot'
        self.connections.grants[('fixture-principal', 'fixture-profile')]['wecom'] = []
        with self.assertRaises(Exception) as caught:
            self.execute()
        self.assertEqual(getattr(caught.exception, 'code', None), 'source_permission_denied')
        self.assertFalse((self.case / 'attempt').exists())
        self.assertEqual(self.adapter.calls, [])

    def test_plan_and_incomplete_send_do_not_import_factory_or_write(self):
        with patch('ack_entry.importlib.import_module', side_effect=AssertionError('factory loaded')):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(['--host-factory', 'not_loaded:factory']), 0)
            self.assertFalse(json.loads(output.getvalue())['send'])
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                main(['--send', '--root', str(self.case / 'attempt')])
            self.assertEqual(caught.exception.code, 2)
        self.assertFalse((self.case / 'attempt').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
