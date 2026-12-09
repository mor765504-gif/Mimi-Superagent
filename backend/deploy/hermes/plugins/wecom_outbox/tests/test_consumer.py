import asyncio
import fcntl
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adapters.notify import WecomOutboxNotifier
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.hermes.plugins.wecom_outbox import live_gateway, register


class FakeAdapter:
    def __init__(self):
        self.is_connected = True
        self._ws = SimpleNamespace(closed=False)
        self.calls = []
        self.fail = False

    async def _send_proactive_markdown(self, chat, content):
        return self.record('markdown', chat, content)

    async def _send_request(self, cmd, body):
        return self.record(cmd, body)

    async def _upload_media_bytes(self, data, kind, filename):
        self.record('upload', data, kind, filename)
        return {'media_id':'media', 'type':kind}

    async def _send_media_message(self, chat, kind, media_id):
        return self.record('media', chat, kind, media_id)

    def record(self, *args):
        self.calls.append(args)
        if self.fail:
            return {'errcode': 500, 'errmsg':'fake failure'}
        return {'errcode':0, 'headers':{'req_id':'remote-id'}}


def provision_offline_store(root):
    from assisthub_core.store import Store
    from assisthub_core.notification_delivery import NotificationFence
    db = root/'core.db'
    store = Store(db, root/'blobs')
    with NotificationFence(str(db)+'.notification-fence').hold():
        pass
    store.close()
    return db


class ConsumerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.writer = WecomOutboxNotifier(self.root, source='test')
        self.adapter = FakeAdapter()
        self.now = 100000.0
        db = provision_offline_store(self.root)
        self.env = patch.dict('os.environ', {'ASSISTHUB_WECOM_OWNER_USERID':'owner-id',
                                             'ASSISTHUB_DB_PATH':str(db)}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.consumer = self.make_consumer()

    def make_consumer(self):
        return OutboxConsumer(self.root, lambda:self.adapter, clock=lambda:self.now)

    def receipt(self, mid, folder='sent'):
        return json.loads((self.root/folder/f'{mid}.receipt.json').read_text())

    async def test_routes_owner_and_four_kinds(self):
        file = self.root/'sample.png'
        file.write_bytes(b'pixels')
        ids = [self.writer.send_markdown('hello'),
               self.writer.send_card({'card_type':'text_notice'}, to='chat:second'),
               self.writer.send_file(file), self.writer.send_image(file)]
        await self.consumer.process_once()
        calls = self.adapter.calls
        self.assertIn(('markdown','owner-id','hello'), calls)
        self.assertIn(('aibot_send_msg', {'chatid':'second','msgtype':'template_card',
                       'template_card':{'card_type':'text_notice'}}), calls)
        self.assertIn(('upload', b'pixels','file','sample.png'), calls)
        self.assertIn(('upload', b'pixels','image','sample.png'), calls)
        for mid in ids:
            self.assertTrue((self.root/'sent'/f'{mid}.json').exists())
            self.assertEqual(self.receipt(mid)['status'], 'sent')
            self.assertEqual(self.receipt(mid)['remote_receipt_id'], 'remote-id')

    async def test_ambiguous_acks_are_unknown_and_never_retried_after_reconstruction(self):
        from unittest.mock import AsyncMock
        for response in ({}, None, {'errcode':None}, {'errcode':False}, {'errcode':'0'},
                         {'errcode':0}, {'errcode':0, 'headers':{'req_id':''}}):
            with self.subTest(response=response):
                mid = self.writer.send_markdown('ambiguous')
                with patch.object(self.adapter, '_send_proactive_markdown',
                                  new=AsyncMock(return_value=response)) as send:
                    await self.consumer.process_once()
                    self.consumer = self.make_consumer()
                    self.now += 60
                    await self.consumer.process_once()
                    send.assert_awaited_once()
                receipt = self.receipt(mid, 'failed')
                self.assertEqual(receipt['status'], 'delivery_unknown')
                self.assertNotIn('remote_receipt_id', receipt)

    async def test_disconnected_is_queued_without_attempts(self):
        mid = self.writer.send_markdown('queued')
        for value in [None, self.adapter]:
            self.adapter.is_connected = False
            self.consumer.adapter_provider = lambda:value
            await self.consumer.process_once()
        self.adapter.is_connected = True
        self.adapter._ws.closed = True
        self.consumer.adapter_provider = lambda:self.adapter
        await self.consumer.process_once()
        self.assertEqual(self.adapter.calls, [])
        self.assertTrue((self.root/'new'/f'{mid}.json').exists())
        self.adapter._ws.closed = False
        await self.consumer.process_once()
        self.assertEqual(self.receipt(mid)['attempts'], 1)

    async def test_dedupe_survives_restart_and_expires_after_24h(self):
        first = self.writer.send_markdown('one', dedupe_key='same')
        await self.consumer.process_once()
        second = self.writer.send_markdown('two', dedupe_key='same')
        self.consumer = self.make_consumer()
        await self.consumer.process_once()
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertEqual(self.receipt(second)['status'], 'deduplicated')
        self.assertEqual(self.receipt(second)['duplicate_of'], first)
        self.now += 86401
        self.writer.send_markdown('three', dedupe_key='same')
        await self.consumer.process_once()
        self.assertEqual(len(self.adapter.calls), 2)

    async def test_per_chat_25_per_sliding_minute_survives_restart(self):
        for i in range(26):
            self.writer.send_markdown(str(i))
        self.writer.send_markdown('other', to='chat:other')
        await self.consumer.process_once()
        self.assertEqual(len(self.adapter.calls), 26)
        self.assertEqual(len(list((self.root/'new').glob('*.json'))), 1)
        self.consumer = self.make_consumer()
        self.now += 59
        await self.consumer.process_once()
        self.assertEqual(len(self.adapter.calls), 26)
        self.now += 1
        await self.consumer.process_once()
        self.assertEqual(len(self.adapter.calls), 27)

    async def test_three_retries_then_failed_with_durable_attempts(self):
        mid = self.writer.send_markdown('fail')
        self.adapter.fail = True
        for attempt in range(4):
            self.consumer = self.make_consumer()
            await self.consumer.process_once()
            self.now += 60
        self.assertEqual(len(self.adapter.calls), 4)
        self.assertEqual(self.receipt(mid, 'failed')['status'], 'failed')
        self.assertEqual(self.receipt(mid, 'failed')['attempts'], 4)
        self.assertFalse((self.root/'new'/f'{mid}.json').exists())

    async def test_retry_can_recover_and_backoff_is_observed(self):
        mid = self.writer.send_markdown('retry')
        self.adapter.fail = True
        await self.consumer.process_once()
        await self.consumer.process_once()
        self.assertEqual(len(self.adapter.calls), 1)
        self.now += 60
        self.adapter.fail = False
        await self.consumer.process_once()
        self.assertEqual(self.receipt(mid)['attempts'], 2)

    async def test_bad_kind_and_oversized_input_are_failed_without_send(self):
        for kind, body in [('video',{}), ('markdown',{'content':'x'*4001})]:
            mid = self.writer.send_markdown('valid')
            path = self.root/'new'/f'{mid}.json'
            msg = json.loads(path.read_text())
            msg.update(kind=kind, body=body)
            path.write_text(json.dumps(msg))
            await self.consumer.process_once()
            self.assertEqual(self.receipt(mid,'failed')['status'], 'rejected')
        self.assertEqual(self.adapter.calls, [])

    async def test_media_revalidated_after_enqueue(self):
        path = self.root/'growing.bin'
        path.write_bytes(b'x')
        mid = self.writer.send_image(path)
        with path.open('wb') as stream:
            stream.truncate(10*1024*1024+1)
        await self.consumer.process_once()
        self.assertEqual(self.receipt(mid,'failed')['status'], 'rejected')
        self.assertEqual(self.adapter.calls, [])

    async def test_unconfigured_owner_waits(self):
        mid = self.writer.send_markdown('wait')
        with patch.dict('os.environ', {'ASSISTHUB_WECOM_OWNER_USERID':''}):
            await self.consumer.process_once()
        self.assertTrue((self.root/'new'/f'{mid}.json').exists())
        self.assertEqual(self.adapter.calls, [])

    async def test_parallel_ticks_do_not_double_send(self):
        self.writer.send_markdown('once')
        entered, release = asyncio.Event(), asyncio.Event()
        async def send(chat, text):
            response = self.adapter.record('markdown', chat, text)
            entered.set()
            await release.wait()
            return response
        self.adapter._send_proactive_markdown = send
        first = asyncio.create_task(self.consumer.process_once())
        try:
            await asyncio.wait_for(entered.wait(), 3)
            # Prove the flock itself is held, independently of id suppression.
            with (self.root/'.consumer.lock').open('a') as probe:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # The second tick cannot even enter state/receipt handling.
            second = self.make_consumer()
            with patch.object(second, '_load_state', side_effect=AssertionError('lock bypassed')):
                await asyncio.wait_for(second.process_once(), 3)
            self.assertFalse(first.done())
            self.assertEqual(len(self.adapter.calls), 1)
        finally:
            release.set()
            await first
        self.assertEqual(len(self.adapter.calls), 1)

    async def test_corrupt_json_does_not_block_good_message(self):
        (self.root/'new'/'broken.json').write_text('{')
        mid = self.writer.send_markdown('good')
        await self.consumer.process_once()
        self.assertEqual(self.receipt(mid)['status'], 'sent')
        self.assertEqual(self.receipt('broken','failed')['status'], 'rejected')

    async def test_sensitive_success_redacts_archived_envelope_and_receipt(self):
        mid = self.writer.send_markdown('123456', sensitive=True)
        await self.consumer.process_once()
        archived = json.loads((self.root/'sent'/f'{mid}.json').read_text())
        self.assertEqual(archived['body'], {'redacted':True, 'length':6})
        receipt = self.receipt(mid)
        self.assertNotIn('body', receipt)
        self.assert_sensitive_material_absent(mid, 'sent')

    async def test_sensitive_retry_exhaustion_redacts_failed_envelope(self):
        mid = self.writer.send_markdown('123456', sensitive=True)
        self.adapter.fail = True
        for _ in range(4):
            await self.consumer.process_once()
            self.now += 60
        archived = json.loads((self.root/'failed'/f'{mid}.json').read_text())
        self.assertEqual(archived['body'], {'redacted':True, 'length':6})
        receipt = self.receipt(mid, 'failed')
        self.assertNotIn('body', receipt)
        self.assert_sensitive_material_absent(mid, 'failed')

    async def test_sensitive_crash_recovery_redacts_delivery_unknown_archive(self):
        mid = self.writer.send_markdown('123456', sensitive=True)
        entered = asyncio.Event()
        async def interrupted(chat, content):
            self.adapter.record('markdown', chat, content)
            entered.set()
            await asyncio.Event().wait()
        with patch.object(self.adapter, '_send_proactive_markdown', side_effect=interrupted):
            task = asyncio.create_task(self.consumer.process_once())
            await asyncio.wait_for(entered.wait(), 3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.consumer = self.make_consumer()
        await self.consumer.process_once()
        archived = json.loads((self.root/'failed'/f'{mid}.json').read_text())
        self.assertEqual(archived['body'], {'redacted':True, 'length':6})
        receipt = self.receipt(mid, 'failed')
        self.assertEqual(receipt['status'], 'delivery_unknown')
        self.assert_sensitive_material_absent(mid, 'failed')

    def assert_sensitive_material_absent(self, mid, folder):
        secret = '123456'
        candidate_hashes = {
            hashlib.sha256(secret.encode()).hexdigest(),
            hashlib.sha256(json.dumps({'content':secret}, ensure_ascii=False, sort_keys=True,
                                      separators=(',', ':')).encode()).hexdigest(),
        }
        paths = list((self.root/folder).iterdir()) + [
            self.root/'.consumer-index.sqlite3', self.root/'.consumer-state.json']
        for path in paths:
            content = path.read_bytes()
            self.assertNotIn(secret.encode(), content, str(path))
            for digest in candidate_hashes:
                self.assertNotIn(digest.encode(), content, str(path))


class WiringTests(unittest.TestCase):
    def test_live_gateway_resolves_default_only(self):
        calls=[]
        adapter=object()
        runner=SimpleNamespace(_primary_profile_name='default', _gateway_loop=object(),
                 _authorization_adapter=lambda platform, profile: calls.append((platform,profile)) or adapter)
        fake_run=SimpleNamespace(_gateway_runner_ref=lambda:runner)
        fake_config=SimpleNamespace(Platform=SimpleNamespace(WECOM='wecom'))
        with patch.dict('sys.modules', {'gateway.run':fake_run, 'gateway.config':fake_config}):
            self.assertEqual(live_gateway(), (runner,adapter))
            self.assertEqual(calls, [('wecom','default')])
            runner._primary_profile_name='wecom-office'
            self.assertEqual(live_gateway(), (None,None))

    def test_other_profile_does_not_start_service(self):
        ctx=SimpleNamespace(profile_name='wecom-office')
        with patch('deploy.hermes.plugins.wecom_outbox.GatewayService') as service:
            register(ctx)
            service.assert_not_called()

class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    setUp = ConsumerTests.setUp
    make_consumer = ConsumerTests.make_consumer
    receipt = ConsumerTests.receipt
    async def test_receipt_before_move_recovers_without_resend(self):
        mid = self.writer.send_markdown('one', dedupe_key='recover')
        await self.consumer.process_once()
        (self.root/'sent'/f'{mid}.json').rename(self.root/'new'/f'{mid}.json')
        (self.root/'.consumer-state.json').unlink()
        self.consumer = self.make_consumer()
        await self.consumer.process_once()
        self.writer.send_markdown('two', dedupe_key='recover')
        await self.consumer.process_once()
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertTrue((self.root/'sent'/f'{mid}.json').exists())

    async def test_corrupt_state_fails_closed(self):
        self.writer.send_markdown('one')
        (self.root/'.consumer-state.json').write_text('{')
        with self.assertRaises(ValueError):
            await self.consumer.process_once()
        self.assertEqual(self.adapter.calls, [])
        self.assertEqual(len(list((self.root/'new').glob('*.json'))), 1)

    async def test_send_exception_is_unknown_without_retry_and_has_no_secrets(self):
        mid = self.writer.send_markdown('one')
        async def explode(*args):
            raise RuntimeError('secret-do-not-record')
        self.adapter._send_proactive_markdown = explode
        for i in range(4):
            await self.consumer.process_once()
            self.now += 60
        receipt = self.receipt(mid, 'failed')
        self.assertEqual(receipt['attempts'], 1)
        self.assertEqual(receipt['status'], 'delivery_unknown')
        self.assertNotIn('secret-do-not-record', json.dumps(receipt))


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_registration_sends_on_gateway_loop_and_unloads(self):
        from deploy.hermes.plugins.wecom_outbox import GatewayService
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        db = provision_offline_store(root)
        writer = WecomOutboxNotifier(root)
        mid = writer.send_markdown('boot')
        adapter = FakeAdapter()
        sent = asyncio.Event()
        loop = asyncio.get_running_loop()
        async def send(chat, text):
            self.assertIs(asyncio.get_running_loop(), loop)
            response = adapter.record('markdown', chat, text)
            sent.set()
            return response
        adapter._send_proactive_markdown = send
        tasks, unload = [], []
        def spawn(coro, *, name):
            task = loop.create_task(coro, name=name)
            tasks.append(task)
            return task
        ctx = SimpleNamespace(profile_name='default', on_unload=unload.append, spawn_task=spawn)
        runner = SimpleNamespace(_gateway_loop=loop)
        with patch.dict('os.environ', {'ASSISTHUB_WECOM_OUTBOX':str(root),
                                      'ASSISTHUB_WECOM_OWNER_USERID':'owner-id',
                                      'ASSISTHUB_DB_PATH':str(db)}, clear=True), \
                patch('deploy.hermes.plugins.wecom_outbox.live_gateway', return_value=(runner,adapter)):
            await asyncio.to_thread(register, ctx)
            await asyncio.wait_for(sent.wait(), 3)
            async def wait_for_archive():
                while not await asyncio.to_thread((root/'sent'/f'{mid}.json').exists):
                    await asyncio.sleep(0.005)
            await asyncio.wait_for(wait_for_archive(), 3)
            self.assertTrue((root/'sent'/f'{mid}.json').exists())
            self.assertEqual(len(tasks), 1)
            unload[0]()
            with self.assertRaises(asyncio.CancelledError):
                await tasks[0]

    async def test_unloaded_service_never_launches_scheduled_task(self):
        from deploy.hermes.plugins.wecom_outbox import GatewayService
        ctx = SimpleNamespace(spawn_task=lambda *a,**kw:self.fail('launched after unload'))
        service = GatewayService(ctx)
        service.stop()
        service._launch()
        self.assertIsNone(service.task)

class StateCapacityTests(unittest.IsolatedAsyncioTestCase):
    setUp = ConsumerTests.setUp
    make_consumer = ConsumerTests.make_consumer
    receipt = ConsumerTests.receipt

    async def test_valid_large_dedupe_state_does_not_stop_delivery(self):
        state = {'dedupe':{f'{i}'+('x'*1024):{'at':self.now,'id':str(i)} for i in range(1100)},
                 'rate':{}, 'pending':{}}
        (self.root/'.consumer-state.json').write_text(json.dumps(state))
        mid = self.writer.send_markdown('next')
        await self.consumer.process_once()
        self.assertEqual(self.receipt(mid)['status'], 'sent')

class MalformedSpoolTests(unittest.IsolatedAsyncioTestCase):
    setUp = ConsumerTests.setUp
    make_consumer = ConsumerTests.make_consumer
    receipt = ConsumerTests.receipt

    async def test_dangling_symlink_cannot_block_valid_work(self):
        (self.root/'new'/'broken.json').symlink_to(self.root/'missing')
        mid = self.writer.send_markdown('next')
        await self.consumer.process_once()
        self.assertEqual(self.receipt(mid)['status'], 'sent')
        self.assertEqual(self.receipt('broken','failed')['status'], 'rejected')
