"""r1 regression tests: storage faults, event-loop responsiveness and scope."""
import asyncio
import errno
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

import test_consumer as baseline
import deploy.hermes.plugins.wecom_outbox.consumer as module


class RepairTests(unittest.IsolatedAsyncioTestCase):
    setUp = baseline.ConsumerTests.setUp
    make_consumer = baseline.ConsumerTests.make_consumer
    receipt = baseline.ConsumerTests.receipt

    async def test_receipt_write_failure_never_resends_and_repairs_after_restart(self):
        mid = self.writer.send_markdown('private-body', dedupe_key='key')
        original = module.atomic_json
        def broken(root, destination, value):
            if destination.name.endswith('.receipt.json'):
                raise OSError(errno.ENOSPC, 'disk full')
            return original(root, destination, value)
        with patch.object(module, 'atomic_json', side_effect=broken):
            # Storage failure must stay inside the consumer, with the id suppressed.
            await self.consumer.process_once()
            self.now += 60
            await self.make_consumer().process_once()
        self.assertEqual(len(self.adapter.calls), 1)
        await self.make_consumer().process_once()
        self.assertEqual(self.receipt(mid)['status'], 'sent')

    async def test_move_failure_never_resends_and_repairs(self):
        mid = self.writer.send_markdown('move')
        original = module.os.replace
        def broken(source, destination):
            if Path(source).parent == self.root/'new':
                raise OSError(errno.EIO, 'move failed')
            return original(source, destination)
        with patch.object(module.os, 'replace', side_effect=broken):
            await self.consumer.process_once()
            self.now += 60
            await self.make_consumer().process_once()
        await self.make_consumer().process_once()
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertTrue((self.root/'sent'/f'{mid}.json').exists())

    async def test_post_send_save_failure_retries_in_place_and_retains_pending(self):
        mid = self.writer.send_markdown('save')
        original = self.consumer._save
        failed = []
        def broken(state):
            if self.adapter.calls:
                failed.append(True)
                raise OSError(errno.EIO, 'save failed')
            return original(state)
        with patch.object(self.consumer, '_save', side_effect=broken):
            await self.consumer.process_once()
            self.assertGreaterEqual(len(failed), 3)
            self.assertEqual(self.consumer.status()['receipt_pending'], 1)
            self.now += 60
            await self.consumer.process_once()
        await self.consumer.process_once()  # new/ is empty, but repair still has to run.
        self.assertEqual(self.consumer.status()['receipt_pending'], 0)
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertEqual(self.receipt(mid)['status'], 'sent')

    async def test_send_intent_is_durable_before_send_and_restart_never_resends(self):
        mid = self.writer.send_markdown('cancel')
        entered, release = asyncio.Event(), asyncio.Event()
        async def send(chat, content):
            self.adapter.record('markdown', chat, content)
            entered.set()
            await release.wait()
            return {'errcode':0}
        self.adapter._send_proactive_markdown = send
        task = asyncio.create_task(self.consumer.process_once())
        await asyncio.wait_for(entered.wait(), 3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        release.set()
        self.now += 60
        await self.make_consumer().process_once()
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertEqual(self.receipt(mid, 'failed')['status'], 'delivery_unknown')

    async def test_failed_intent_persistence_prevents_network_send(self):
        mid = self.writer.send_markdown('intent')
        with patch.object(self.consumer, '_begin_send', side_effect=OSError(errno.ENOSPC, 'full')):
            with self.assertRaises(OSError):
                await self.consumer.process_once()
        self.assertEqual(self.adapter.calls, [])
        self.assertTrue((self.root/'new'/f'{mid}.json').exists())

    async def test_idle_tick_never_loads_state(self):
        with patch.object(self.consumer, '_load_state', side_effect=AssertionError('idle state load')):
            await self.consumer.process_once()

    async def test_dedupe_index_does_not_read_historical_receipts(self):
        first = self.writer.send_markdown('first', dedupe_key='key')
        await self.consumer.process_once()
        self.writer.send_markdown('second', dedupe_key='key')
        original = Path.read_text
        def guarded(path, *args, **kwargs):
            if path.parent == self.root/'sent':
                self.fail('historical receipt scanned')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', guarded):
            await self.make_consumer().process_once()
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertTrue((self.root/'sent'/f'{first}.receipt.json').exists())

    async def test_file_io_and_fsync_leave_gateway_loop_responsive(self):
        file = self.root/'large.bin'
        file.write_bytes(b'x' * (20*1024*1024))
        self.writer.send_file(file)
        loop_thread = threading.get_ident()
        original_open, original_fsync = Path.open, module.os.fsync
        def guarded_open(path, *args, **kwargs):
            self.assertNotEqual(threading.get_ident(), loop_thread, 'file opened on gateway loop')
            return original_open(path, *args, **kwargs)
        def guarded_fsync(*args):
            self.assertNotEqual(threading.get_ident(), loop_thread, 'fsync on gateway loop')
            return original_fsync(*args)
        with patch.object(Path, 'open', guarded_open), patch.object(module.os, 'fsync', guarded_fsync):
            await self.consumer.process_once()
        self.assertEqual(self.adapter.calls[0][0], 'upload')

    async def test_old_sent_and_failed_receipts_cleaned_without_replaying_ids(self):
        mid = self.writer.send_markdown('old')
        await self.consumer.process_once()
        replay = (self.root/'sent'/f'{mid}.json').read_bytes()
        for folder in ('sent', 'failed'):
            (self.root/folder/'old.receipt.json').write_text(json.dumps({'v':1, 'id':'old', 'status':'failed' if folder == 'failed' else 'sent', 'at':self.now}))
            (self.root/folder/'old.json').write_text('{}')
            os.utime(self.root/folder/'old.receipt.json', (self.now, self.now))
        os.utime(self.root/'sent'/f'{mid}.receipt.json', (self.now, self.now))
        self.now += 30*86400+1
        await self.consumer.process_once()  # maintenance also works on an idle spool.
        for folder in ('sent', 'failed'):
            self.assertFalse((self.root/folder/'old.receipt.json').exists())
            self.assertFalse((self.root/folder/'old.json').exists())
        self.assertFalse((self.root/'sent'/f'{mid}.receipt.json').exists())
        (self.root/'new'/f'{mid}.json').write_bytes(replay)
        await self.make_consumer().process_once()
        self.assertEqual(len(self.adapter.calls), 1)

    async def test_dedupe_scoped_by_to_and_key_across_restart(self):
        self.writer.send_markdown('owner', dedupe_key='same')
        self.writer.send_markdown('group-a', to='chat:a', dedupe_key='same')
        self.writer.send_markdown('group-b', to='chat:b', dedupe_key='same')
        await self.consumer.process_once()
        duplicate = self.writer.send_markdown('group-a-again', to='chat:a', dedupe_key='same')
        await self.make_consumer().process_once()
        self.assertEqual(len(self.adapter.calls), 3)
        self.assertEqual(self.receipt(duplicate)['status'], 'deduplicated')

    async def test_owner_warning_once_and_status_recovers_without_body(self):
        mid = self.writer.send_markdown('do-not-log-this-body')
        with patch.dict('os.environ', {'ASSISTHUB_WECOM_OWNER_USERID':''}):
            with self.assertLogs(module.log, level='WARNING') as captured:
                await self.consumer.process_once()
                await self.consumer.process_once()
            self.assertEqual(len(captured.output), 1)
            self.assertNotIn('do-not-log-this-body', ''.join(captured.output))
            self.assertIn('ASSISTHUB_WECOM_OWNER_USERID', captured.output[0])
            self.assertEqual(self.consumer.status()['blocked_reason'], 'owner_unconfigured')
        await self.consumer.process_once()
        self.assertIsNone(self.consumer.status()['blocked_reason'])
        self.assertEqual(self.receipt(mid)['status'], 'sent')

    async def test_transient_receipt_failure_repairs_in_same_tick(self):
        mid = self.writer.send_markdown('transient')
        original = module.atomic_json
        failures = []
        def broken(root, destination, value):
            if destination.name.endswith('.receipt.json') and not failures:
                failures.append(True)
                raise OSError(errno.ENOSPC, 'full once')
            return original(root, destination, value)
        with patch.object(module, 'atomic_json', side_effect=broken):
            await self.consumer.process_once()
        self.assertEqual(len(failures), 1)
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertEqual(self.receipt(mid)['status'], 'sent')
        self.assertEqual(self.consumer.status()['receipt_pending'], 0)

    async def test_ack_index_failure_keeps_durable_intent_and_never_resends(self):
        mid = self.writer.send_markdown('index fault', dedupe_key='key')
        original = self.consumer._index
        def broken():
            if self.adapter.calls:
                raise OSError(errno.EIO, 'index unavailable after ack')
            return original()
        with patch.object(self.consumer, '_index', side_effect=broken):
            await self.consumer.process_once()
        self.assertEqual(self.consumer.status()['receipt_pending'], 1)
        # Lost process memory cannot prove an acknowledgement, but the durable
        # intent must still prevent another external effect.
        await self.make_consumer().process_once()
        self.assertEqual(self.receipt(mid, 'failed')['status'], 'delivery_unknown')
        duplicate = self.writer.send_markdown('second logical id', dedupe_key='key')
        await self.make_consumer().process_once()
        self.assertEqual(self.receipt(duplicate)['status'], 'deduplicated')
        self.assertEqual(len(self.adapter.calls), 1)
